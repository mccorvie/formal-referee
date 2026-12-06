module

public import Statements
public import FixtureLib.Sec2

/-!
Target assembly connecting the library to `Statements.FixtureTarget`.
-/

namespace FixtureLib

/-- Paper: Theorem 2.2 (Main Target), p. 7. -/
public theorem main_target_from_lib : FixtureTarget := by
  intro a b
  exact (sec2_diamond a b).1

end FixtureLib
