import Lean

/-!
Shared duplicate-declaration ownership and memoized transitive axiom audit.

Adapted from TauCetiProject/TauCeti `scripts/Axioms.lean` and
google-deepmind/formal-papers `scripts/Axioms.lean` (Apache-2.0):
1. Rejects any declaration owned by two distinct modules when at least one owner is in `<LibName>`.
2. Walks the transitive axiom closure of all declarations in `<LibName>` (excluding `<LibName>.Meta.*`)
   using a single shared cache (near-linear vs. per-declaration `collectAxioms`).
3. Permits foundational Lean axioms (`propext`, `Classical.choice`, `Quot.sound`), kernel-verified
   private `<thm>.standardResultAx` axioms declared via `standard_result` (paired identically with a
   `@[standard_result]` theorem in the same non-`Meta` `<LibName>.*` module), and (during WIP with
   `--allow-sorry`) `sorryAx`.
4. Always rejects `Lean.ofReduceBool`, `Lean.ofReduceNat`, `Lean.trustCompiler`, raw `axiom`s,
   and unpaired `.standardResultAx` constants.
5. Prints `standard-results-used: [...]` listing every named literature dependency reached.

    lake env lean --run scripts/lean/Axioms.lean --lib <LibName> [--allow-sorry] [Mod1 Mod2 ...]
-/

open Lean

def pathToModule (p : System.FilePath) : Name :=
  (p.withExtension "").components.foldl (fun n s => Name.mkStr n s) Name.anonymous

partial def collectLeanModules (dir : System.FilePath) : IO (Array Name) := do
  let mut acc := #[]
  if !(← dir.pathExists) then return acc
  for entry in (← dir.readDir) do
    if (← entry.path.isDir) then
      if entry.fileName == "External" || entry.fileName == "Meta" then continue
      acc := acc ++ (← collectLeanModules entry.path)
    else if entry.path.extension == some "lean" then
      acc := acc.push (pathToModule entry.path)
  return acc

def declOwningMod (env : Environment) (declName : Name) : Name :=
  (env.getModuleIdxFor? declName).bind (env.header.moduleNames[·.toNat]?) |>.getD env.mainModule

def isAllowedStandardResultMod (libName mod : Name) : Bool :=
  libName.isPrefixOf mod && mod != libName && !(libName ++ `Meta).isPrefixOf mod

/-- Read serialized `TagAttribute` declaration names directly from `.olean` `ModuleData.entries`. -/
unsafe def collectTaggedDecls (env : Environment) (extName : Name) : NameSet := Id.run do
  let mut out : NameSet := {}
  for md in env.header.moduleData do
    for (ename, entries) in md.entries do
      if ename == extName then
        for entry in entries do
          out := out.insert (unsafeCast entry : Name)
  return out

/-- Return `some thmName` iff `axName` is a valid private `<thmName>.standardResultAx` axiom
in a non-`Meta` `<libName>.*` module paired identically with a `@[standard_result]` theorem. -/
def standardResultOfAxiom? (env : Environment) (libName : Name) (stdSet : NameSet) (axName : Name) :
    Option Name := do
  guard (isPrivateName axName)
  let privEnv := env.setExporting false
  let .axiomInfo axVal ← privEnv.checked.get.find? axName | none
  let axMod := declOwningMod privEnv axName
  guard (isAllowedStandardResultMod libName axMod)
  let .str thmName "standardResultAx" ← privateToUserName? axName | none
  guard (axName == mkPrivateNameCore axMod (.str thmName "standardResultAx"))
  let .thmInfo thmVal ← privEnv.checked.get.find? thmName | none
  guard (privEnv.getModuleIdxFor? thmName == privEnv.getModuleIdxFor? axName)
  guard (stdSet.contains thmName && thmVal.levelParams == axVal.levelParams && thmVal.type == axVal.type)
  guard (thmVal.value == mkConst axName (axVal.levelParams.map mkLevelParam))
  return thmName

abbrev AxiomCacheM := ReaderT (Environment × Name × NameSet × List Name) (StateM (Lean.NameMap Bool))

partial def reachesDisallowedAxiom (c : Name) : AxiomCacheM Bool := do
  if let some res := (← get).find? c then return res
  modify (·.insert c false)
  let (env, libName, stdSet, allowed) ← read
  let anyExpr (es : Array Expr) : AxiomCacheM Bool :=
    es.anyM fun e => e.getUsedConstants.anyM reachesDisallowedAxiom
  let res ← match env.checked.get.find? c with
    | some (.axiomInfo v) =>
        let ok := allowed.contains c || (standardResultOfAxiom? env libName stdSet c).isSome
        if !ok then pure true else anyExpr #[v.type]
    | some (.defnInfo v)   => anyExpr #[v.type, v.value]
    | some (.thmInfo v)    => anyExpr #[v.type, v.value]
    | some (.opaqueInfo v) => anyExpr #[v.type, v.value]
    | some (.quotInfo _)   => pure false
    | some (.ctorInfo v)   => anyExpr #[v.type]
    | some (.recInfo v)    => anyExpr #[v.type]
    | some (.inductInfo v) =>
        if (← anyExpr #[v.type]) then pure true else v.ctors.anyM reachesDisallowedAxiom
    | none                 => pure false
  modify (·.insert c res)
  return res

def collectExtraAxioms (env : Environment) (allowed : List Name) (root : Name) : List Name := Id.run do
  let privEnv := env.setExporting false
  let mut visited : NameSet := {}
  let mut extra : NameSet := {}
  let mut stack : Array Name := #[root]
  while h : stack.size > 0 do
    let c := stack[stack.size - 1]
    stack := stack.pop
    if visited.contains c then continue
    visited := visited.insert c
    match privEnv.checked.get.find? c with
    | some (.axiomInfo v) =>
        if !allowed.contains c then extra := extra.insert c
        for u in v.type.getUsedConstants do stack := stack.push u
    | some (.defnInfo v)   =>
        for u in v.type.getUsedConstants do stack := stack.push u
        for u in v.value.getUsedConstants do stack := stack.push u
    | some (.thmInfo v)    =>
        for u in v.type.getUsedConstants do stack := stack.push u
        for u in v.value.getUsedConstants do stack := stack.push u
    | some (.opaqueInfo v) =>
        for u in v.type.getUsedConstants do stack := stack.push u
        for u in v.value.getUsedConstants do stack := stack.push u
    | some (.ctorInfo v)   =>
        for u in v.type.getUsedConstants do stack := stack.push u
    | some (.recInfo v)    =>
        for u in v.type.getUsedConstants do stack := stack.push u
    | some (.inductInfo v) =>
        for u in v.type.getUsedConstants do stack := stack.push u
        for ctor in v.ctors do stack := stack.push ctor
    | _ => pure ()
  return (extra.toList.toArray.qsort (fun a b => a.toString < b.toString)).toList

def checkDuplicates (env : Environment) (localModules : NameSet) : IO UInt32 := do
  let modules := env.header.moduleNames
  let mut localNames : NameSet := {}
  for i in [:modules.size] do
    if localModules.contains modules[i]! then
      for name in env.header.moduleData[i]!.constNames do
        localNames := localNames.insert name
  let mut owners : NameMap Name := {}
  let mut collisions : Array (Name × Name × Name) := #[]
  let mut collisionNames : NameSet := {}
  for i in [:modules.size] do
    let mod := modules[i]!
    for name in env.header.moduleData[i]!.constNames do
      if !localNames.contains name then continue
      match owners.find? name with
      | none => owners := owners.insert name mod
      | some previous =>
        if previous != mod && (localModules.contains mod || localModules.contains previous) then
          collisions := collisions.push (name, previous, mod)
          collisionNames := collisionNames.insert name
        if localModules.contains mod then owners := owners.insert name mod
  let mut explicitNames : NameSet := {}
  for i in [:modules.size] do
    for (name, _) in declRangeExt.getModuleEntries env i do
      if collisionNames.contains name then
        explicitNames := explicitNames.insert name
  let mut bad := 0
  for (name, previous, mod) in collisions do
    if !explicitNames.contains name && isReservedName env name then continue
    if isPrivateName name then continue
    IO.eprintln s!"duplicate-declarations: {name} is declared in both {previous} and {mod}"
    bad := bad + 1
  if bad != 0 then
    return 1
  return 0

partial def parseArgs (args : List String) (lib : Option String := none)
    (allowSorry : Bool := false) (mods : List String := []) :
    Option (String × Bool × List String) :=
  match args with
  | [] => lib.map fun l => (l, allowSorry, mods.reverse)
  | "--lib" :: l :: rest => parseArgs rest (some l) allowSorry mods
  | "--allow-sorry" :: rest => parseArgs rest lib true mods
  | m :: rest => parseArgs rest lib allowSorry (m :: mods)

unsafe def main (args : List String) : IO UInt32 := do
  let some (lib, allowSorry, explicit) := parseArgs args
    | IO.eprintln "usage: lake env lean --run scripts/lean/Axioms.lean --lib <LibName> [--allow-sorry] [Mod ...]"
      return 2
  initSearchPath (← findSysroot)
  let libName := lib.toName
  let metaPrefix := libName ++ `Meta
  let inLib (m : Name) : Bool := (m == libName || libName.isPrefixOf m) && !(m == metaPrefix || metaPrefix.isPrefixOf m)
  let modules : Array Name ←
    if explicit.isEmpty then
      collectLeanModules (lib : System.FilePath)
    else
      pure (explicit.toArray.map (·.toName))
  if modules.isEmpty then
    IO.println s!"axioms: 0 modules under {lib}."
    return 0
  let env ← importModules (modules.map ({ module := ·, importAll := true })) {} (trustLevel := 1024)
  let privEnv := env.setExporting false
  let localSet : NameSet := modules.foldl (fun s m => s.insert m) {}
  let dupRc ← checkDuplicates env localSet
  if dupRc != 0 then
    return 1
  let stdSet := collectTaggedDecls env `standard_result
  let allowed : List Name :=
    if allowSorry then [``propext, ``Classical.choice, ``Quot.sound, ``sorryAx]
    else [``propext, ``Classical.choice, ``Quot.sound]
  let modNames := env.header.moduleNames
  let mut candidates : Array Name := #[]
  let mut usedStdResults : NameSet := {}
  for (declName, _) in privEnv.constants.toList do
    if let some idx := privEnv.getModuleIdxFor? declName then
      if let some m := modNames[idx.toNat]? then
        if inLib m && localSet.contains m then
          candidates := candidates.push declName
          if let some thmName := standardResultOfAxiom? privEnv libName stdSet declName then
            usedStdResults := usedStdResults.insert thmName
  let offenders : Array Name :=
    ((candidates.filterM reachesDisallowedAxiom).run (privEnv, libName, stdSet, allowed)).run' {}
  if offenders.isEmpty then
    let stdList := (usedStdResults.toList.toArray.qsort (fun a b => a.toString < b.toString)).map toString
    IO.println s!"axioms: audited {candidates.size} declaration(s) in {lib}; all within allowlist (+ {stdList.size} kernel-verified standard_result(s))."
    IO.println s!"standard-results-used: {(toJson stdList).compress}"
    return 0
  IO.eprintln s!"axioms: {offenders.size} declaration(s) in {lib} use disallowed axioms:"
  let mut msgs : Array String := #[]
  for declName in offenders do
    let bad := (collectExtraAxioms privEnv allowed declName).filter fun a =>
      (standardResultOfAxiom? privEnv libName stdSet a).isNone
    msgs := msgs.push s!"  {declName} -> {bad}"
  for msg in msgs.qsort (· < ·) do
    IO.eprintln msg
  return 1
