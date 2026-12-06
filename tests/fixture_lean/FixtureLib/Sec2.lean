module

public import FixtureLib.Defs
public import FixtureLib.Sec1

/-!
Section 2: Diamond join over `Defs` and `Sec1`.
-/

namespace FixtureLib

/-- Paper: Proposition 2.1, p. 6. -/
public theorem sec2_diamond (a b : Weight) :
    (WeightSum a b).val = (WeightSum b a).val ∧ IsBalanced a.val := by
  exact ⟨sec1_comm a b, sec1_already_proved a.val⟩

end FixtureLib
