import Lean

/-!
Shared duplicate-declaration ownership and memoized transitive axiom audit.

Adapted from TauCetiProject/TauCeti `scripts/Axioms.lean` (Apache-2.0):
1. Rejects any declaration owned by two distinct modules when at least one owner is in `<LibName>`.
2. Walks the transitive axiom closure of all declarations in `<LibName>` using a single shared
   `NameMap Bool` cache (near-linear vs. per-declaration `collectAxioms`).
3. Permits `propext`, `Classical.choice`, `Quot.sound`, and (during WIP with `--allow-sorry`)
   `sorryAx`. Always rejects `Lean.ofReduceBool`, `Lean.ofReduceNat`, `Lean.trustCompiler`,
   and custom `axiom`s.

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
      if entry.fileName == "External" then continue
      acc := acc ++ (← collectLeanModules entry.path)
    else if entry.path.extension == some "lean" then
      acc := acc.push (pathToModule entry.path)
  return acc

abbrev AxiomCacheM := ReaderT (Environment × List Name) (StateM (Lean.NameMap Bool))

partial def reachesDisallowedAxiom (c : Name) : AxiomCacheM Bool := do
  if let some res := (← get).find? c then return res
  modify (·.insert c false)
  let (env, allowed) ← read
  let anyExpr (es : Array Expr) : AxiomCacheM Bool :=
    es.anyM fun e => e.getUsedConstants.anyM reachesDisallowedAxiom
  let res ← match env.constants.find? c with
    | some (.axiomInfo v) =>
        if !allowed.contains c then pure true else anyExpr #[v.type]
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

def collectBadAxioms (env : Environment) (allowed : List Name) (root : Name) : List Name := Id.run do
  let mut visited : NameSet := {}
  let mut bad : NameSet := {}
  let mut stack : Array Name := #[root]
  while h : stack.size > 0 do
    let c := stack[stack.size - 1]
    stack := stack.pop
    if visited.contains c then continue
    visited := visited.insert c
    match env.constants.find? c with
    | some (.axiomInfo v) =>
        if !allowed.contains c then bad := bad.insert c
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
  return (bad.toList.toArray.qsort (fun a b => a.toString < b.toString)).toList

partial def parseArgs (args : List String) (lib : Option String := none)
    (allowSorry : Bool := false) (mods : List String := []) :
    Option (String × Bool × List String) :=
  match args with
  | [] => lib.map fun l => (l, allowSorry, mods.reverse)
  | "--lib" :: l :: rest => parseArgs rest (some l) allowSorry mods
  | "--allow-sorry" :: rest => parseArgs rest lib true mods
  | m :: rest => parseArgs rest lib allowSorry (m :: mods)

def main (args : List String) : IO UInt32 := do
  let some (lib, allowSorry, explicit) := parseArgs args
    | IO.eprintln "usage: lake env lean --run scripts/lean/Axioms.lean --lib <LibName> [--allow-sorry] [Mod ...]"
      return 2
  initSearchPath (← findSysroot)
  let libName := lib.toName
  let inLib (m : Name) : Bool := m == libName || libName.isPrefixOf m
  let modules : Array Name ←
    if explicit.isEmpty then
      collectLeanModules (lib : System.FilePath)
    else
      pure (explicit.toArray.map (·.toName))
  if modules.isEmpty then
    IO.println s!"axioms: 0 modules under {lib}."
    return 0
  let env ← importModules (modules.map ({ module := · })) {} (trustLevel := 1024)
  let localSet : NameSet := modules.foldl (fun s m => s.insert m) {}
  let dupRc ← checkDuplicates env localSet
  if dupRc != 0 then
    return 1
  let allowed : List Name :=
    if allowSorry then [``propext, ``Classical.choice, ``Quot.sound, ``sorryAx]
    else [``propext, ``Classical.choice, ``Quot.sound]
  let modNames := env.header.moduleNames
  let mut candidates : Array Name := #[]
  for (declName, _) in env.constants.toList do
    if let some idx := env.getModuleIdxFor? declName then
      if let some m := modNames[idx.toNat]? then
        if inLib m && localSet.contains m then
          candidates := candidates.push declName
  let offenders : Array Name :=
    ((candidates.filterM reachesDisallowedAxiom).run (env, allowed)).run' {}
  if offenders.isEmpty then
    IO.println s!"axioms: audited {candidates.size} declaration(s) in {lib}; all within allowlist."
    return 0
  IO.eprintln s!"axioms: {offenders.size} declaration(s) in {lib} use disallowed axioms:"
  let mut msgs : Array String := #[]
  for declName in offenders do
    let bad := collectBadAxioms env allowed declName
    msgs := msgs.push s!"  {declName} -> {bad}"
  for msg in msgs.qsort (· < ·) do
    IO.eprintln msg
  return 1
