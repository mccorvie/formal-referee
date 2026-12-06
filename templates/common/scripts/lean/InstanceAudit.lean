import Lean
open Lean

/-!
Constant-name-only audit for accidental default topologies, uniformities, or bornologies on
derived types (subtypes, submodules, function spaces). Never expands or prints raw `Expr` terms.

Reports any public declaration in the given modules whose statement mentions BOTH a topological /
uniform / bornological predicate (`Continuous`, `IsClosed`, `Dense`, `Tendsto`, `Summable`,
`IsCompact`, `IsHomeomorph`) AND a default derived-type instance (`instTopologicalSpaceSubtype`,
`Pi.topologicalSpace`, `Subtype.instUniformSpace`, `Pi.uniformSpace`, `Bornology.induced`, etc.).

    lake env lean --run scripts/lean/InstanceAudit.lean <Mod1> <Mod2> ...
-/

def topoPredicates : List String := [
  "Continuous", "ContinuousOn", "ContinuousAt", "IsClosed", "IsOpen", "Dense",
  "Filter.Tendsto", "Summable", "IsCompact", "IsHomeomorph", "Homeomorph", "UniformContinuous"
]

def defaultDerivedInstances : List String := [
  "instTopologicalSpaceSubtype", "Pi.topologicalSpace", "Subtype.instUniformSpace",
  "Pi.uniformSpace", "Submodule.topologicalSpace", "Bornology.induced",
  "TopologicalSpace.induced", "UniformSpace.comap"
]

def matchesAny (name : String) (patterns : List String) : Bool :=
  patterns.any fun p => name == p || name.endsWith s!".{p}"

def main (args : List String) : IO UInt32 := do
  if args.isEmpty then return 0
  initSearchPath (← findSysroot)
  let modules := args.toArray.map (·.toName)
  let env ← importModules (modules.map ({ module := · })) {} (trustLevel := 1024)
  let wanted : Std.HashSet Name := Std.HashSet.ofArray modules
  let mut rows : Array String := #[]
  for (name, info) in env.constants.toList do
    if isPrivateName name || name.isInternalDetail then continue
    let some idx := env.getModuleIdxFor? name | continue
    let mod := env.header.moduleNames[idx.toNat]!
    unless wanted.contains mod do continue
    let used := info.type.getUsedConstants.map toString
    let preds := used.filter fun u => matchesAny u topoPredicates
    if preds.isEmpty then continue
    let insts := used.filter fun u => matchesAny u defaultDerivedInstances
    if insts.isEmpty then continue
    let pStr := String.intercalate "," preds.toList.eraseDups
    let iStr := String.intercalate "," insts.toList.eraseDups
    rows := rows.push s!"{mod}\t{name}\t{pStr}\t{iStr}"
  for row in rows.qsort (· < ·) do
    IO.println row
  return 0
