# Adapted from openshell-dev-guide/tools/install-shell-warning.sh.
# Copyright (c) 2026 Project contributors. SPDX-License-Identifier: MIT
# See shell-warning.LICENSE. This is a reminder, not access control.
# Sourced by interactive shell startup files. Tools and SSH probes stay quiet.
case $- in
  *i*)
    if [ -t 1 ] && [ "${_OPENSHELL_WARNING_PID:-}" != "$$" ]; then
      _OPENSHELL_WARNING_PID=$$
      if [ -n "${TERM:-}" ] && [ "$TERM" != dumb ]; then
        printf '\033[1;31m%s\033[0m\n' \
          'OPENSHELL VM - CODEX CAN ACCESS THIS TERMINAL' \
          'DO NOT enter real API keys, passwords or deployment tokens.' \
          'Add application credentials on the trusted host machine.'
      else
        printf '%s\n' \
          'OPENSHELL VM - CODEX CAN ACCESS THIS TERMINAL' \
          'DO NOT enter real API keys, passwords or deployment tokens.' \
          'Add application credentials on the trusted host machine.'
      fi
    fi
    ;;
esac
