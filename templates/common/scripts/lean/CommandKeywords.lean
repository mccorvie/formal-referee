import Lean
open Lean Parser

/-!
Exports Lean's leading command tokens (`command <tok>`) and word-splitting suffixes
(`tail <text>`) for `plain_proof.py`. Fails loudly if Lean's parser tables ever break an
invariant `plain_proof.py` relies on.

    lake env lean --run scripts/lean/CommandKeywords.lean <Mod1> <Mod2> ...
-/

def wordChar (c : Char) : Bool := c.isAlphanum && c.toNat < 128 || c == '_'

def tail? (t : String) : Option String :=
  let cs := t.toList.reverse.takeWhile wordChar |>.reverse
  if cs.isEmpty || cs.length == t.length then none else some (String.ofList cs)

unsafe def main (args : List String) : IO UInt32 := do
  enableInitializersExecution
  initSearchPath (← findSysroot)
  let modules := args.toArray.map (·.toName)
  let env ← importModules (modules.map ({ module := · })) {} (trustLevel := 1024) (loadExts := true)
  let state := parserExtension.getState env
  let some cat := state.categories.find? `command
    | throw <| IO.userError "no `command` syntax category"
  let leading := cat.tables.leadingTable.toList.map (·.1.toString (escape := false))
  let trailing := cat.tables.trailingTable.toList.map (·.1.toString (escape := false))
  let tokens := state.tokens.findPrefix ""
  let mut problems : Array String := #[]
  unless cat.tables.leadingParsers.isEmpty do
    problems := problems.push "a command parser does not begin with a fixed token"
  unless cat.tables.trailingParsers.isEmpty && trailing == ["in"] do
    problems := problems.push s!"commands can be continued by tokens other than `in`: {trailing}"
  for t in tokens do
    if t.contains ' ' || t.contains '"' || t.contains '«' then
      problems := problems.push s!"token with a space, quote or «: {t}"
    if (t.splitOn "--").length > 1 && t != "/--" then
      problems := problems.push s!"token containing --: {t}"
    if (t.splitOn "-/").length > 1 then
      problems := problems.push s!"token containing -/: {t}"
    if (t.splitOn "/-").length > 1 && t != "/--" && t != "/-!" then
      problems := problems.push s!"token containing /-: {t}"
  unless problems.isEmpty do
    for p in problems do IO.eprintln s!"CommandKeywords: {p}"
    return 1
  for t in leading.toArray.qsort (· < ·) do
    IO.println s!"command {t}"
  let tails := tokens.filterMap tail? |>.qsort (· < ·)
  let mut last := ""
  for t in tails do
    if t != last then IO.println s!"tail {t}"
    last := t
  return 0
