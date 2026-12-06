module

/-!
Empty root module for FixtureLib. Lake builds every module under `FixtureLib/`
via `globs = ["FixtureLib.+"]` so concurrent proof tasks never conflict here.
-/
