module

public import FixtureLib.Defs

/-!
Minimal target statement module audited by human referees.
-/

@[expose] public section

namespace FixtureLib

def FixtureTarget : Prop :=
  ∀ a b : Weight, (WeightSum a b).val = (WeightSum b a).val

end FixtureLib
