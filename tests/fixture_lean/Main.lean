module

public import Statements
public import FixtureLib.Targets

/-!
Solution proving `Challenge.lean` from `FixtureLib`.
-/

namespace FixtureLib

public theorem main_target : FixtureTarget :=
  main_target_from_lib

end FixtureLib
