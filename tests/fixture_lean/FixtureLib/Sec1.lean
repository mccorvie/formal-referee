module

public import FixtureLib.Sec1_Imports
import FixtureLib.Meta.StandardResult

/-!
Section 1: Core lemmas (two open sorrys, one recorded Gap, one kernel-tracked standard_result, one proved).
-/

namespace FixtureLib

/-- Paper: Lemma 1.0, p. 2. -/
public theorem sec1_already_proved (n : Nat) : IsBalanced n := by
  exact Nat.add_zero n

/-- Paper: Lemma 1.1, p. 2. -/
public theorem sec1_comm (a b : Weight) : (WeightSum a b).val = (WeightSum b a).val := by
  sorry

/-- Paper: Lemma 1.2, p. 3. -/
public theorem sec1_assoc (a b c : Weight) :
    (WeightSum (WeightSum a b) c).val = (WeightSum a (WeightSum b c)).val := by
  sorry

/-- Paper: Claim 1.3, p. 4.
Gap: manuscript omits hypothesis check; recorded as erratum E-001.
-/
public theorem sec1_recorded_gap (n : Nat) : n = n := by
  sorry

/-- Paper: Fact 1.4, p. 5.
Standard result: commutativity of natural number addition, standard in literature.
-/
public standard_result sec1_standard_result (n m : Nat) : n + m = m + n

end FixtureLib
