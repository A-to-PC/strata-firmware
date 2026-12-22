#!/bin/sh
# The Obico link tool on the printer's own python. See strata-obico.py.
#
# A shell in front for the one thing python cannot do for itself: pick the
# interpreter. FF_PYTHON comes from strata-env.sh, as for every service here.
MODDIR=/usr/data/strata
[ -f $MODDIR/strata-env.sh ] && . $MODDIR/strata-env.sh
exec "${FF_PYTHON:-$MODDIR/bin/python3.13}" "$MODDIR/bin/strata-obico.py" "$@"
