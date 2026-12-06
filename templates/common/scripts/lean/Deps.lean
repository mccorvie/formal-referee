import Lean
open Lean

/-!
Prints one JSON object per line for every constant of the given modules: its kind, module,
import-order index, project constants used in its type (`t`) and body (`v`), direct `sorryAx`
flag (`s`), source range (`r`), and docstring (`doc`).

Loads modules at `OLeanLevel.private` (the default of `importModules`), so proof terms are
visible even when modules opt into the module system. Dependencies are read from elaborated
terms, never guessed from source text.

    lake env lean --run scripts/lean/Deps.lean <Mod1> <Mod2> ...
-/

def kindOf : ConstantInfo → String
  | .thmInfo _ => "theorem"
  | .defnInfo _ => "def"
  | .opaqueInfo _ => "opaque"
  | .axiomInfo _ => "axiom"
  | .inductInfo _ => "inductive"
  | .ctorInfo _ => "constructor"
  | .recInfo _ => "recursor"
  | .quotInfo _ => "quot"

def main (args : List String) : IO UInt32 := do
  if args.isEmpty then return 0
  initSearchPath (← findSysroot)
  let modules := args.toArray.map (·.toName)
  let env ← importModules (modules.map ({ module := · })) {} (trustLevel := 1024)
  let wanted : Std.HashSet Name := Std.HashSet.ofArray modules
  let moduleOf (name : Name) : Option (Name × Nat) := do
    let idx ← env.getModuleIdxFor? name
    let m := env.header.moduleNames[idx.toNat]!
    if wanted.contains m then some (m, idx.toNat) else none
  let project (e : Expr) : Array String :=
    (e.getUsedConstants.filter (moduleOf · |>.isSome)).map toString |>.qsort (· < ·)
  let out ← IO.getStdout
  for (name, info) in env.constants.toList do
    let some (m, mi) := moduleOf name | continue
    let value? : Option Expr := match info with
      | .defnInfo d => some d.value
      | .thmInfo t => some t.value
      | .opaqueInfo o => some o.value
      | _ => none
    let mut fields : List (String × Json) := [
      ("n", toJson (toString name)),
      ("k", toJson (kindOf info)),
      ("m", toJson (toString m)),
      ("mi", toJson mi),
      ("t", toJson (project info.type))
    ]
    if let some v := value? then
      fields := fields ++ [
        ("v", toJson (project v)),
        ("s", toJson (v.getUsedConstants.contains ``sorryAx))
      ]
    match info with
    | .ctorInfo c => fields := fields ++ [("of", toJson (toString c.induct))]
    | .recInfo r => fields := fields ++ [("of", toJson (toString (r.all.headD .anonymous)))]
    | _ => pure ()
    let ranges? := declRangeExt.find? (level := .exported) env name <|>
      declRangeExt.find? (level := .server) env name
    if let some rs := ranges? then
      fields := fields ++ [
        ("r", toJson #[rs.range.pos.line, rs.range.pos.column,
          rs.range.endPos.line, rs.range.endPos.column]),
        ("sel", toJson #[rs.selectionRange.pos.line, rs.selectionRange.pos.column])
      ]
    let doc? := docStringExt.find? (level := .exported) env name <|>
      docStringExt.find? (level := .server) env name
    if let some doc := doc? then
      fields := fields ++ [("doc", toJson doc)]
    out.putStrLn (Json.mkObj fields).compress
  return 0
