import Lean

/-!
Verify that every built module under `<LibName>` opted into Lean 4's module system
(leading `module` keyword) by inspecting `ModuleData.isModule` directly on the compiled
`.olean` headers via `readModuleData` without loading Mathlib.

Adapted from TauCetiProject/TauCeti `scripts/ModuleSystem.lean` (Apache-2.0).

    lake env lean --run scripts/lean/ModuleSystem.lean --lib <LibName> [Mod1 Mod2 ...]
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

@[noinline] def getIsModule (modData : Lean.ModuleData) : BaseIO Bool :=
  return modData.isModule

unsafe def moduleIsOptedIn (m : Name) : IO (Option Bool) := do
  let olean ← findOLean m
  if !(← olean.pathExists) then return none
  let (data, region) ← readModuleData olean
  let isModule ← getIsModule data
  region.free
  return some isModule

unsafe def main (args : List String) : IO UInt32 := do
  let (lib, explicit) ← match args with
    | "--lib" :: lib :: rest => pure (lib, rest)
    | _ =>
      IO.eprintln "usage: lake env lean --run scripts/lean/ModuleSystem.lean --lib <LibName> [Mod ...]"
      return 2
  initSearchPath (← findSysroot)
  let modules : Array Name ←
    if explicit.isEmpty then
      let rootFile : System.FilePath := s!"{lib}.lean"
      let sub ← collectLeanModules (lib : System.FilePath)
      if ← rootFile.pathExists then pure (#[lib.toName] ++ sub) else pure sub
    else
      pure (explicit.toArray.map (·.toName))
  if modules.isEmpty then
    IO.println s!"module-system: 0 modules to check under {lib}."
    return 0
  let mut bad : Array Name := #[]
  for m in modules do
    match ← moduleIsOptedIn m with
    | some true => pure ()
    | some false => bad := bad.push m
    | none =>
      IO.eprintln s!"module-system: missing `.olean` for {m} (run `lake build` first)"
      bad := bad.push m
  if bad.isEmpty then
    IO.println s!"module-system: all {modules.size} module(s) opt into the module system."
    return 0
  else
    IO.eprintln s!"module-system: {bad.size} of {modules.size} module(s) do not opt into `module`:"
    for m in bad do IO.eprintln s!"  {m}"
    IO.eprintln "Add `module` as the first line of each file and use `public import` only for public API."
    return 1
