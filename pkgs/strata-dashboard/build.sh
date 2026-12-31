#!/usr/bin/env bash
# Strata Dashboard: the built files from its own repo, copied into payload/.
# Nothing is compiled here; to update, build the dashboard (npm run build) and
# replace payload/www/strata-dashboard with its dist/.
set -euo pipefail
. ./bin/common.sh
. pkgs/lib.sh

pkg_begin strata-dashboard || exit 0
pkg_intree

[ -f "$PKG_DIR/payload/www/strata-dashboard/index.html" ] || pkg_die \
    "strata-dashboard: no index.html in payload/www/strata-dashboard -- port 82
     would be served empty"

pkg_stage "$PKG_DIR/payload/www/strata-dashboard" "www/strata-dashboard"
find "$PKG_WORK/stage$MODDIR/www/strata-dashboard" -type d -exec chmod 755 {} +
find "$PKG_WORK/stage$MODDIR/www/strata-dashboard" -type f -exec chmod 644 {} +
pkg_ship "www/strata-dashboard"
pkg_end
