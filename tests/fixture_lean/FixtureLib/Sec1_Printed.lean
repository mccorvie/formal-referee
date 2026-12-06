module

public import FixtureLib.Defs

/-!
Leaf refutation file recording a counterexample to a printed claim from Section 1.
Nothing in the main chain imports this file.
-/

namespace FixtureLib

/-- Paper: Printed Claim 1.5, p. 5.
Deviation: E2 counterexample to printed claim `∀ n, n + 1 = n`.
-/
public theorem printed_claim_1_5_false : ¬ (∀ n : Nat, n + 1 = n) := by
  intro h
  have h0 := h 0
  cases h0

end FixtureLib
