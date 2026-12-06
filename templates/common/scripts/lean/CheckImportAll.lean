import Lean.Elab.Import

open Lean

/-!
Compare a candidate git tree against its base commit and reject any newly added `import all`
in library Lean files. Parses file headers only; never elaborates candidate code.

    lean --run scripts/lean/CheckImportAll.lean --lib <LibName> BASE CANDIDATE

Exit codes:
  0  ok (no new `import all`)
  3  new `import all` added
  4  invalid Lean import header in candidate
  2  usage or checker error
-/

private def gitOutput (args : Array String) : IO String := do
  let result ← IO.Process.output { cmd := "git", args := #["-c", "core.fsmonitor=false"] ++ args }
  if result.exitCode != 0 then
    throw (IO.userError result.stderr.trimAscii.toString)
  return result.stdout

private def importAllModules (path source : String) : IO (Option (Array Name)) := do
  let (header, _, messages) ← Parser.parseHeader (Parser.mkInputContext source path)
  if messages.hasErrors then
    return none
  return some <| (Elab.HeaderSyntax.imports header false).filterMap fun entry =>
    if entry.importAll then some entry.module else none

private def checkFiles (libPrefix extPrefix base candidate : String) : List String → IO UInt32
  | status :: path :: rest => do
    let mut added := false
    if path.endsWith ".lean" && path.startsWith libPrefix && !path.startsWith extPrefix then
      let old ← if status == "A" then pure #[] else do
        let some imports ← importAllModules path (← gitOutput #["cat-file", "blob", s!"{base}:{path}"])
          | throw (IO.userError s!"could not parse Lean import header in base {path}")
        pure imports
      let some new ← importAllModules path (← gitOutput #["cat-file", "blob", s!"{candidate}:{path}"])
        | IO.eprintln s!"{path}: invalid Lean import header"
          return 4
      for mod in new do
        unless old.contains mod do
          let display := (toString mod).replace "@" "＠" |>.replace "`" "｀" |>.replace "\n" " "
          IO.println s!"{path}: new `import all {display}`"
          added := true
    let later ← checkFiles libPrefix extPrefix base candidate rest
    return if added && later == 0 then 3 else later
  | [] | [""] => pure 0
  | _ => throw (IO.userError "invalid changed-file list from git")

def main (args : List String) : IO UInt32 := do
  let (lib, base, candidate) ← match args with
    | ["--lib", lib, base, candidate] => pure (lib, base, candidate)
    | _ =>
      IO.eprintln "usage: lean --run scripts/lean/CheckImportAll.lean --lib <LibName> BASE CANDIDATE"
      return 2
  try
    let libDir := s!"{lib}/"
    let extDir := s!"{lib}/External/"
    let changes ← gitOutput #["diff", "--name-status", "-z", "--diff-filter=AM", "--no-renames",
      "--no-ext-diff", base, candidate, "--", libDir]
    checkFiles libDir extDir base candidate (changes.splitOn (String.singleton (Char.ofNat 0)))
  catch e =>
    IO.eprintln s!"import check: {e}"
    return 2
