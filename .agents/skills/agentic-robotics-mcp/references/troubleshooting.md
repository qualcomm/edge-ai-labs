# Targeted startup checks

- Missing overlay: build `common/ros` first, then `applications/robotics/puppypi/ros` with their build scripts. Do not copy `build/`, `install/`, or `log/` from another checkout.
- Wrong interpreter/import origin: use a fresh shell, source Jazzy, activate this checkout's `.venv`, then source its PuppyPi overlay. Entry-point shebangs contain the build interpreter; rebuild after changing environment location.
