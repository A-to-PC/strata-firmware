#!/usr/bin/env bash
# strata-board-firmware -- Strata's board firmware for the four Creator 5 boards,
# FlashForge's stock board firmware (every set), and strata-board-fw, which
# flashes it, checks it and puts stock back. Also FlashForge's VDS dryer
# firmware and strata-vds-fw, which updates the VDS with it. Only exists with BUILD_BOARD_FW=1
# (pkg.conf).
#
# THE STRATA SET IS FLASHFORGE'S OWN board firmware from control 1.3.3
# (FlashForge 2.0.2): its eBoard, heaterBoard and levelBoard exactly as they
# ship, and its mainboard with our patch from tools/mainboard-patch (the
# 198 Hz X/Y hum fix, and a version string the boards report as
# "?-20260529_142047-strata"). The patch is assembled here with the
# bare-metal ARM binutils from docker/Dockerfile.build -- not pkg_toolchain,
# which is the printer's MIPS compiler -- and the result must be byte for byte
# the file proven on a printer on 18/12/2026 (STRATA_MAINBOARD_SHA256).
set -euo pipefail
. ./bin/common.sh
. pkgs/lib.sh

STRATA_FROM=1.3.3
STRATA_MAINBOARD_SHA256=d05feaa4bbfb11a1c9e6ba50bbc401cf6153851d7919d5fdea5163cd465bf5f1
# The VDS dryer's firmware: FlashForge's own, from the same stock package as
# the strata set, exactly as it ships (Jason, 22/12/2026: the VDS stays stock;
# Strata only updates it with FlashForge's newer VDS firmware). Flashed by
# strata-vds-fw when ff_vds is asked to (VDS_FIRMWARE_UPDATE).
VDS_FROM=1.3.3
VDS_HEX=VDS_V1.0.5_0.hex
VDS_SHA256=0f9804bd78b3fc15a17ac0915a994e1f542963caf5bb6463dd0f3e883f3b55b6

pkg_begin board-firmware || exit 0
pkg_intree
command -v arm-none-eabi-as >/dev/null 2>&1 || pkg_die \
    "board-firmware: no arm-none-eabi-as -- rebuild the image (make image)"

# FlashForge's stock board firmware, every distinct set, each with the flash
# tools from the same release, so strata-board-fw can put stock back on any
# printer with no USB stick (STOCK_BOARD_SETS in versions.env). Taken out of
# the pinned stock packages and checked file by file against the sums below:
# a package that changed under the same name fails here, not on a printer.
# COVERS: the FlashForge control versions whose boards run that set.
_pins() {
    case "$1" in
    1.1.7) cat <<'EOF'
aab206ccb1b84e0a0985f880d935f320cf0bc81520c6386872313c2685f33a04  eBoard.hex
b4da25d421dda792355f1ab12609e27016bb48264ac10af8b6e4c9a90cc7b320  heaterBoard.hex
14b342dae06edcafde0844aed165c273071a9ae750b7933975259b4c7a3e9cb1  levelBoard.hex
475a44ba28c548446c7336c3d180150e3783111f2aae24ade9586d9d597a1c44  mainBoardGD.hex
c258bf965a92dad33b15bff616ef3ac72e958618b9cbb059f0a9cd4602c51f68  IAPCommand
7e606622d394dc356f42001f9ac476901b31aeb2c051b0640c6533c3157063dd  ISPCommand
EOF
    ;;
    1.2.3) cat <<'EOF'
27cf6ccebf874a0db1a3ba6711c04c1f86ac107ff526f9a7c514928c01cb1146  eBoard.hex
9783a60a114622474133ed4919db98d1e255163fc7bcc1721377f6ddf502fb66  heaterBoard.hex
eeff8c6b5379dccddec1181d05615e4497e2a10e1c883a4548cbcd3d25a4d29d  levelBoard.hex
b4c96f4a20616ee64e614277bd9d3d758480d4b0b1380284d55aa17c6276e60e  mainBoardGD.hex
c258bf965a92dad33b15bff616ef3ac72e958618b9cbb059f0a9cd4602c51f68  IAPCommand
39dcd4d31a400ece16431165c600b1d00c7384f8e43dd6607f0f240595b85420  ISPCommand
EOF
    ;;
    1.2.5) cat <<'EOF'
27c282efd1d43d684e83a8005f50b864ca434a7a169c99b7df5f1068111cc8c1  eBoard.hex
9783a60a114622474133ed4919db98d1e255163fc7bcc1721377f6ddf502fb66  heaterBoard.hex
6ee3de459829a484b52b253e3bdf01647da3cadf84edb37af3eef562d5b65fbf  levelBoard.hex
745b369b36849feef63a4ef58fd18022ccd962e880b712d886137c8332186adb  mainBoardGD.hex
c258bf965a92dad33b15bff616ef3ac72e958618b9cbb059f0a9cd4602c51f68  IAPCommand
39dcd4d31a400ece16431165c600b1d00c7384f8e43dd6607f0f240595b85420  ISPCommand
EOF
    ;;
    1.2.6) cat <<'EOF'
27c282efd1d43d684e83a8005f50b864ca434a7a169c99b7df5f1068111cc8c1  eBoard.hex
7bb425ff7aee914a3a5d3a152a619ad99c0385d043a1a73693d5cf33a2bde328  heaterBoard.hex
6ee3de459829a484b52b253e3bdf01647da3cadf84edb37af3eef562d5b65fbf  levelBoard.hex
6fb0538ac5188c842f5544d953e27d237ac8edb419144b5b78852a23cf03bf0e  mainBoardGD.hex
c258bf965a92dad33b15bff616ef3ac72e958618b9cbb059f0a9cd4602c51f68  IAPCommand
39dcd4d31a400ece16431165c600b1d00c7384f8e43dd6607f0f240595b85420  ISPCommand
EOF
    ;;
    1.2.9) cat <<'EOF'
a4e48fc34bab57b53ced1be974dd50755d46e44b9d457e2b25713d65bb9c2391  eBoard.hex
7b921afd494db4804d93f2527aff56c73ffd1c821a02a40e2601b0cc55327be8  heaterBoard.hex
439798198666fcc7d59bdc3ab6e5fdf6cdb06005d1ffd80c8f1858716645845e  levelBoard.hex
6177f390680153c22a8650fa4c2ae78c91fc18997fef02d6e3c21726c9c2ffaa  mainBoardGD.hex
c258bf965a92dad33b15bff616ef3ac72e958618b9cbb059f0a9cd4602c51f68  IAPCommand
39dcd4d31a400ece16431165c600b1d00c7384f8e43dd6607f0f240595b85420  ISPCommand
EOF
    ;;
    1.3.3) cat <<'EOF'
8b162e24aee02b33c43b78c6d2c15049fe9a41a884849db0868f98afbc688ca2  eBoard.hex
54fb1b09fe52d481c3093d52c7f9284f6c038f9da47e7a52eb0ad4984439741b  heaterBoard.hex
af945a24e2a3505b2f6189961a866c094f4f342885c2839b4d8e60057da405ad  levelBoard.hex
6177f390680153c22a8650fa4c2ae78c91fc18997fef02d6e3c21726c9c2ffaa  mainBoardGD.hex
d842e7569033ee5442fdd741e93be2f121ad1de6c74c7a2b5a4d082faf5d8087  IAPCommand
312b7b32797c1c415f5262db3851bad2a06e90a72bc6a11b859c99e8062c9383  ISPCommand
EOF
    ;;
    *) return 1 ;;
    esac
}
_covers() {
    case "$1" in
    1.1.7) echo "1.1.7" ;;
    1.2.3) echo "1.2.3" ;;
    1.2.5) echo "1.2.5" ;;
    1.2.6) echo "1.2.6" ;;
    1.2.9) echo "1.2.9 1.3.0 1.3.1" ;;
    1.3.3) echo "1.3.3" ;;
    *) return 1 ;;
    esac
}
[ -n "${STOCK_BOARD_SETS:-}" ] || pkg_die "board-firmware: STOCK_BOARD_SETS is not set (versions.env)"
[ -n "${FF_KEY:-}" ] || pkg_die "board-firmware: FF_KEY is not set (config.env); it opens the stock packages"
_stock="$PWD/$PKG_WORK/stock"
_unp="$PWD/$PKG_WORK/stock-unpack"
for _s in $STOCK_BOARD_SETS; do
    _id=$(printf '%s' "$_s" | cut -d: -f1)
    _file=$(printf '%s' "$_s" | cut -d: -f2)
    _want=$(printf '%s' "$_s" | cut -d: -f3)
    _pkg="$ROOT/vendor/$_file"
    _pins "$_id" >/dev/null || pkg_die "board-firmware: no pinned files for stock set $_id"
    [ -f "$_pkg" ] || pkg_die "board-firmware: no $_file in vendor/ (./bin/fetch-assets.sh)"
    [ "$(sha256sum "$_pkg" | cut -d' ' -f1)" = "$_want" ] \
        || pkg_die "board-firmware: $_file does not match its pin"
    pkg_say "board-firmware: stock set $_id from $_file"
    rm -rf "$_unp"; mkdir -p "$_unp/outer" "$_unp/x" "$_stock/$_id"
    # The printer's own unTar, as bin/unpack.sh does. Parallel-7's files are
    # plain tar (see versions.env); the pins below decide either way.
    if ! { openssl des3 -d -k "$FF_KEY" -salt -md md5 -in "$_pkg" 2>/dev/null \
            | tar -xf - -C "$_unp/outer" 2>/dev/null; }; then
        rm -rf "$_unp/outer"; mkdir -p "$_unp/outer"
        tar -xf "$_pkg" -C "$_unp/outer" \
            || pkg_die "board-firmware: could not open $_file"
    fi
    for _t in "$_unp"/outer/*.tar.xz; do
        tar -xf "$_t" -C "$_unp/x" --wildcards --no-anchored \
            eBoard.hex heaterBoard.hex levelBoard.hex mainBoardGD.hex \
            IAPCommand ISPCommand 'VDS_V*.hex' 2>/dev/null || true
    done
    if [ "$_id" = "$VDS_FROM" ]; then
        _v=$(find "$_unp/x" -name "$VDS_HEX" | head -n1)
        [ -n "$_v" ] || pkg_die "board-firmware: $_file has no $VDS_HEX"
        [ "$(sha256sum "$_v" | cut -d' ' -f1)" = "$VDS_SHA256" ] \
            || pkg_die "board-firmware: $VDS_HEX in $_file is not the pinned file"
        mkdir -p "$PWD/$PKG_WORK/vds"
        cp "$_v" "$PWD/$PKG_WORK/vds/$VDS_HEX"
    fi
    _from=$(dirname "$(find "$_unp/x" -name eBoard.hex | head -n1)")
    for _n in eBoard.hex heaterBoard.hex levelBoard.hex mainBoardGD.hex IAPCommand ISPCommand; do
        [ -f "$_from/$_n" ] || pkg_die "board-firmware: $_file has no $_n beside eBoard.hex"
        cp "$_from/$_n" "$_stock/$_id/$_n"
    done
    _pins "$_id" > "$_stock/$_id/SHA256SUMS"
    ( cd "$_stock/$_id" && sha256sum -c --quiet SHA256SUMS ) \
        || pkg_die "board-firmware: stock set $_id from $_file is not the pinned files"
    _covers "$_id" > "$_stock/$_id/COVERS"
    chmod 0755 "$_stock/$_id/IAPCommand" "$_stock/$_id/ISPCommand"
    chmod 0644 "$_stock/$_id"/*.hex "$_stock/$_id/SHA256SUMS" "$_stock/$_id/COVERS"
done
rm -rf "$_unp"

# The strata set, from the stock set just checked against its pins
_set="$PWD/$PKG_WORK/set"
mkdir -p "$_set"
[ -f "$_stock/$STRATA_FROM/mainBoardGD.hex" ] \
    || pkg_die "board-firmware: stock set $STRATA_FROM is not in STOCK_BOARD_SETS"
pkg_say "board-firmware: strata set from stock $STRATA_FROM + tools/mainboard-patch"
sh "$ROOT/tools/mainboard-patch/build.sh" "$_stock/$STRATA_FROM/mainBoardGD.hex" \
    "$_set/mainBoardGD.hex" "$PWD/$PKG_WORK/patch" > "$PKG_LOG/patch.log" 2>&1 \
    || { tail -n 20 "$PKG_LOG/patch.log" >&2; pkg_die "board-firmware: the mainboard patch did not build"; }
[ "$(sha256sum "$_set/mainBoardGD.hex" | cut -d' ' -f1)" = "$STRATA_MAINBOARD_SHA256" ] \
    || pkg_die "board-firmware: patched mainboard is not the file proven on the printer"
for _n in eBoard.hex heaterBoard.hex levelBoard.hex; do
    cp "$_stock/$STRATA_FROM/$_n" "$_set/$_n"
done
( cd "$_set" && sha256sum -b eBoard.hex heaterBoard.hex levelBoard.hex mainBoardGD.hex > SHA256SUMS )
chmod 0644 "$_set"/*.hex "$_set/SHA256SUMS"

pkg_stage "$PKG_DIR/payload/bin" "bin"
pkg_stage "$_set" "board-firmware/strata"
pkg_stage "$_stock" "board-firmware/stock"
[ -f "$PWD/$PKG_WORK/vds/$VDS_HEX" ] \
    || pkg_die "board-firmware: stock set $VDS_FROM is not in STOCK_BOARD_SETS (the VDS firmware comes from it)"
( cd "$PWD/$PKG_WORK/vds" && sha256sum -b "$VDS_HEX" > SHA256SUMS )
chmod 0644 "$PWD/$PKG_WORK/vds"/*
pkg_stage "$PWD/$PKG_WORK/vds" "board-firmware/vds"
pkg_ship "bin" "board-firmware"
pkg_end
