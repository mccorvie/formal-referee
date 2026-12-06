module

/-!
Shared definitions for the zero-Mathlib FixtureLib diamond DAG.
-/

@[expose] public section

namespace FixtureLib

/-- Paper: Definition 1.0, p. 1. -/
structure Weight where
  val : Nat

/-- Paper: Definition 1.1, p. 1. -/
def WeightSum (a b : Weight) : Weight :=
  ⟨a.val + b.val⟩

/-- Paper: Definition 1.2, p. 1. -/
def WeightZero : Weight :=
  ⟨0⟩

/-- Paper: Definition 1.3, p. 1. -/
def IsBalanced (n : Nat) : Prop :=
  n + 0 = n

theorem weightSum_val (a b : Weight) : (WeightSum a b).val = a.val + b.val := rfl

theorem weightZero_val : WeightZero.val = 0 := rfl

end FixtureLib
