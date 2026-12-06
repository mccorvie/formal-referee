import Lean
open Lean Meta

/-!
Lists type synonyms declared with `abbrev` in the given modules, with each body's size counted
two ways: as a tree (repeating shared subterms) and as a DAG in memory. One tab-separated line
per synonym, largest tree first:

    name  module  tree-size  in-memory  own-instances  uses  unfolds-to

When structured type synonyms declared with `abbrev` stack on each other, borrowed instance
terms grow exponentially as trees while staying small in memory, causing trivial proofs to hang.
Use `def` with explicit `inferInstanceAs` instances and characterizing lemmas instead.

    lake env lean --run scripts/lean/AbbrevSizes.lean [--min N] <Mod1> <Mod2> ...
-/

partial def treeSize (unfoldMap : Std.HashMap Name Expr) (e : Expr) : StateM (Std.HashMap Expr Nat) Nat := do
  if let some v := (← get)[e]? then return v
  let v ← match e with
    | .const c _ =>
      if let some rhs := unfoldMap[c]? then
        treeSize unfoldMap rhs
      else
        pure 1
    | .app f a => pure (1 + (← treeSize unfoldMap f) + (← treeSize unfoldMap a))
    | .lam _ d b _ | .forallE _ d b _ => pure (1 + (← treeSize unfoldMap d) + (← treeSize unfoldMap b))
    | .letE _ t v b _ => pure (1 + (← treeSize unfoldMap t) + (← treeSize unfoldMap v) + (← treeSize unfoldMap b))
    | .proj _ _ x | .mdata _ x => pure (1 + (← treeSize unfoldMap x))
    | _ => pure 1
  modify (·.insert e v)
  return v

def dagSize (e : Expr) : Nat := Id.run do
  let mut seen : Std.HashSet Expr := {}
  let mut stack := #[e]
  while h : stack.size > 0 do
    let e := stack[stack.size - 1]
    stack := stack.pop
    if seen.contains e then continue
    seen := seen.insert e
    match e with
    | .app f a => stack := stack.push f |>.push a
    | .lam _ t b _ | .forallE _ t b _ => stack := stack.push t |>.push b
    | .letE _ t v b _ => stack := stack.push t |>.push v |>.push b
    | .proj _ _ x | .mdata _ x => stack := stack.push x
    | _ => pure ()
  return seen.size

partial def bodyHead : Expr → Name
  | .lam _ _ b _ | .letE _ _ _ b _ | .mdata _ b => bodyHead b
  | e => e.getAppFn.constName?.getD `_

partial def endsInType : Expr → Bool
  | .forallE _ _ b _ | .mdata _ b => endsInType b
  | .sort u => !u.isZero
  | _ => false

def main (args : List String) : IO UInt32 := do
  let (minSize, args) := match args with
    | "--min" :: n :: rest => (n.toNat!, rest)
    | _ => (0, args)
  if args.isEmpty then
    return 0
  initSearchPath (← findSysroot)
  let modules := args.toArray.map (·.toName)
  let env ← importModules (modules.map ({ module := · })) {} (trustLevel := 1024)
  let wanted : Std.HashSet Name := Std.HashSet.ofArray modules
  let moduleOf (n : Name) : Option Name :=
    (env.getModuleIdxFor? n).map (env.header.moduleNames[·.toNat]!)
  let inWanted (n : Name) : Bool := (moduleOf n).any wanted.contains
  let mut synonyms : Array (Name × DefinitionVal) := #[]
  let mut unfoldMap : Std.HashMap Name Expr := {}
  for (n, c) in env.constants.toList do
    let .defnInfo d := c | continue
    if n.isInternalDetail then continue
    unless getReducibilityStatusCore env n == .reducible do continue
    if isInstanceCore env n then continue
    unless endsInType d.type do continue
    unfoldMap := unfoldMap.insert n d.value
    if inWanted n then
      synonyms := synonyms.push (n, d)
  let names : Std.HashSet Name := Std.HashSet.ofArray (synonyms.map (·.1))
  let ctx : Core.Context := { fileName := "<AbbrevSizes>", fileMap := default, maxHeartbeats := 0 }
  let (own, _) ← MetaM.toIO (ctxCore := ctx) (sCore := { env }) do
    let mut own : Std.HashMap Name Nat := {}
    for (n, c) in env.constants.toList do
      unless isInstanceCore env n do continue
      let heads ← forallTelescope c.type fun _ b =>
        return b.getAppArgs.filterMap (·.getAppFn.constName?)
      for h in heads.toList.eraseDups do
        if names.contains h then own := own.insert h (own.getD h 0 + 1)
    return own
  let mut uses : Std.HashMap Name Nat := {}
  for (n, c) in env.constants.toList do
    if n.isInternalDetail || !inWanted n then continue
    for k in c.type.getUsedConstants do
      if names.contains k then uses := uses.insert k (uses.getD k 0 + 1)
  let mut rows : Array (Nat × String) := #[]
  for (n, d) in synonyms do
    let value := d.value
    let tree := (treeSize unfoldMap value).run' {} |>.run
    if tree < minSize then continue
    let mod := (moduleOf n).getD .anonymous
    rows := rows.push (tree,
      s!"{n}\t{mod}\t{tree}\t{dagSize value}\t{own.getD n 0}\t{uses.getD n 0}\t{bodyHead value}")
  for (_, line) in rows.qsort (fun a b => a.1 > b.1 || (a.1 == b.1 && a.2 < b.2)) do
    IO.println line
  return 0
