module

public meta import Lean

/-!
Kernel-tracked `standard_result` command for the FixtureLib diamond-DAG test fixture.
-/

public meta section

open Lean Elab Command Meta

public initialize standardResultAttr : TagAttribute ←
  registerTagAttribute `standard_result
    "Cited external literature theorem backed by a kernel-verified private `.standardResultAx` axiom."
    (validate := fun _ =>
      throwError "`@[standard_result]` cannot be applied directly; use the `standard_result` command.")
    (ref := `standard_result)

private def isAllowedStandardResultModule (mod : Name) : Bool :=
  (`FixtureLib).isPrefixOf mod && mod != `FixtureLib && !(`FixtureLib.Meta).isPrefixOf mod

elab doc?:(docComment)? attrs?:(Parser.Term.attributes)? pub?:("public ")?
    "standard_result " id:declId sig:declSig : command => do
  let env0 ← getEnv
  let mainMod := env0.mainModule
  unless isAllowedStandardResultModule mainMod do
    throwError m!"`standard_result` is only allowed inside non-`Meta` `FixtureLib.*` modules (not `{mainMod}`)."
  let (rawId, _) := expandDeclIdCore id
  let axShort := rawId ++ `standardResultAx
  let axIdent := mkIdentFrom id axShort
  let axDeclId ← match id with
    | `(Parser.Command.declId| $_:ident $[.{$us,*}]?) =>
      `(Parser.Command.declId| $axIdent $[.{$us,*}]?)
    | _ => throwUnsupportedSyntax
  elabCommand (← `(command| $[$doc?]? private axiom $axDeclId $sig))
  let currNs ← getCurrNamespace
  let env ← getEnv
  let privAxName := mkPrivateName env (currNs ++ axShort)
  let privEnv := env.setExporting false
  let some (.axiomInfo axVal) := privEnv.find? privAxName
    | throwError m!"internal error: failed to locate private axiom `{privAxName}`"
  let thmName := currNs ++ rawId
  let makePublic := pub?.isSome || env.isExporting
  liftCoreM do
    let propOk ← MetaM.run' (isProp axVal.type)
    unless propOk do
      throwErrorAt sig m!"standard_result `{thmName}` must have a `Prop` target type, got `{axVal.type}`"
    let wasExporting := (← getEnv).isExporting
    if makePublic && !wasExporting then
      modifyEnv (·.setExporting true)
    try
      addDecl <| .thmDecl {
        name := thmName
        levelParams := axVal.levelParams
        type := axVal.type
        value := mkConst privAxName (axVal.levelParams.map mkLevelParam)
      }
      standardResultAttr.setTag thmName
    finally
      if makePublic && !wasExporting then
        modifyEnv (·.setExporting false)
  addDeclarationRangesFromSyntax thmName (← getRef) id
  liftTermElabM do
    addDocString' thmName id doc?
    if let some attrs := attrs? then
      let attrInsts ← elabDeclAttrs attrs
      for inst in attrInsts do
        if inst.name == `simp then
          throwErrorAt attrs m!"`@[simp]` is forbidden on `standard_result {thmName}` to prevent silent contagion."
      Term.applyAttributes thmName attrInsts

end
