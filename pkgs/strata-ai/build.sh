#!/usr/bin/env bash
# strata-ai: our loop + Printer Buddy's numpy runner and lite model, unchanged.
set -euo pipefail
. ./bin/common.sh
. pkgs/lib.sh

pkg_begin strata-ai || exit 0
pkg_unpack "$PBSOLO_TGZ"

_src="$PKG_WORK/src/solo-print-buddy-ai-$PBSOLO_VERSION"
for _f in lite_numpy.py LICENSE NOTICE; do
    [ -f "$_src/$_f" ] || pkg_die "strata-ai: no $_f in $(basename "$PBSOLO_TGZ")"
done

# The model is two release files, not an archive: checked again here, because
# a stale copy in vendor/ would otherwise ship under a name that says v1.5.
echo "$PBMODEL_NPZ_SHA256  $PBMODEL_NPZ" | sha256sum -c --quiet \
    || pkg_die "strata-ai: $(basename "$PBMODEL_NPZ") does not match PBMODEL_NPZ_SHA256"
echo "$PBMODEL_JSON_SHA256  $PBMODEL_JSON" | sha256sum -c --quiet \
    || pkg_die "strata-ai: $(basename "$PBMODEL_JSON") does not match PBMODEL_JSON_SHA256"

pkg_stage "$_src/lite_numpy.py" "ai/lite_numpy.py"
pkg_stage "$_src/LICENSE" "ai/LICENSE"
pkg_stage "$_src/NOTICE" "ai/NOTICE"
pkg_stage "$PBMODEL_NPZ" "ai/printer-buddy-lite.npz"
pkg_stage "$PBMODEL_JSON" "ai/model.json"
pkg_stage "$PKG_DIR/payload/bin/strata-ai.py" "bin/strata-ai.py"
pkg_stage "$PKG_DIR/payload/etc/s6-rc/source/ai" "etc/s6-rc/source/ai"
pkg_stage "$PKG_DIR/payload/etc/s6-rc/source/ok-all/contents.d/ai" \
          "etc/s6-rc/source/ok-all/contents.d/ai"
chmod 755 "$PKG_WORK/stage$MODDIR/bin/strata-ai.py" \
          "$PKG_WORK/stage$MODDIR/etc/s6-rc/source/ai/run"
chmod 644 "$PKG_WORK/stage$MODDIR/ai/"*

pkg_ship "ai" "bin/strata-ai.py" "etc/s6-rc/source/ai" \
         "etc/s6-rc/source/ok-all/contents.d/ai"
pkg_end
