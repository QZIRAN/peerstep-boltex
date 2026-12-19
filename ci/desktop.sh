#!/usr/bin/env bash
# Run only in the disposable Linux job, never on a user's desktop.
set -euo pipefail
[[ $CI == 1 && $PEERSTEP_DIR == /*/peerstep && -z ${DISPLAY:-} ]]
root=$PWD
mkdir -m700 "$PEERSTEP_DIR"
cd "$PEERSTEP_DIR"
export HOME=$PWD/home TMPDIR=$PWD/tmp XDG_RUNTIME_DIR=$PWD/runtime
mkdir -m700 "$HOME" "$TMPDIR" "$XDG_RUNTIME_DIR" kit deps packages "$root/evidence"
export PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1
sha=ef14265c0bc314514f5bffd8a0f490b27ece7ab7
curl -fsSL --retry 2 "https://codeload.github.com/SparcleHQ/bolt-apps/tar.gz/$sha" | tar -xz -C kit --strip-components=1
cli=kit/toolkit/bin/bolt-apps.mjs
app=$root/peerstep
node "$cli" lint "$app" --personal
node "$cli" check "$app"
node "$cli" verify "$app"
node "$cli" keygen --out signer.pem >/dev/null
node "$cli" pack "$app" --personal --key signer.pem --out peerstep.boltpack
rm -- signer.pem
python3 -I -B "$root/test_plan.py"
python3 -I -B "$root/test_live.py"

# All additional packages come from signed Ubuntu indexes and are extracted
# in the temporary directory. No elevated command, system install or service.
mkdir -p lists/partial cache/archives/partial
for suite in noble noble-updates noble-security; do
  echo "deb [signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] https://archive.ubuntu.com/ubuntu $suite main universe"
done > ubuntu.list
opts=(-o Dir::State::lists="$PWD/lists" -o Dir::Cache="$PWD/cache"
      -o Dir::Etc::sourcelist="$PWD/ubuntu.list" -o Dir::Etc::sourceparts=-
      -o Acquire::Languages=none -o Acquire::Retries=2)
apt-get "${opts[@]}" update -qq
apt-get "${opts[@]}" -s --no-install-recommends install minisign xdotool openbox tesseract-ocr tesseract-ocr-eng \
  xauth xvfb dbus-x11 python3-gi gir1.2-gtk-3.0 ffmpeg libayatana-appindicator3-1 libwebkit2gtk-4.1-0 \
  | awk '$1=="Inst"{print $2}' > needed
if [[ -s needed ]]; then
  (cd packages && xargs apt-get "${opts[@]}" -qq download < ../needed)
  for f in packages/*.deb; do dpkg-deb -x "$f" deps; done
fi
export PATH="$PWD/deps/usr/bin:$PATH"
export LD_LIBRARY_PATH="$PWD/deps/usr/lib/x86_64-linux-gnu:$PWD/deps/lib/x86_64-linux-gnu:$PWD/deps/usr/lib"
export PYTHONPATH="$PWD/deps/usr/lib/python3/dist-packages"
export GI_TYPELIB_PATH="$PWD/deps/usr/lib/x86_64-linux-gnu/girepository-1.0"
export XDG_DATA_DIRS="$PWD/deps/usr/share:/usr/local/share:/usr/share"
if [[ -d deps/usr/share/glib-2.0/schemas ]]; then glib-compile-schemas deps/usr/share/glib-2.0/schemas; fi
if [[ -d deps/usr/share/tesseract-ocr/5/tessdata ]]; then export TESSDATA_PREFIX="$PWD/deps/usr/share/tesseract-ocr/5/tessdata"; fi
base=https://github.com/SparcleHQ/sparcle.app/releases/download/v1.0.5
file=Bolt-Enterprise-1.0.5-x86_64-unknown-linux-gnu.deb
for f in SHA256SUMS SHA256SUMS.minisig; do curl -fsSL --retry 2 -o "$f" "$base/$f"; done
# Current manifest key from https://sparcle.app/trust/verify-download/
minisign -Vm SHA256SUMS -P 'RWQBt+ogkSEKs9EHr6yPmogrPedM92bneMQlz4SZS2bpSfzhABNpJ7vk'
awk -v f="$file" '$2==f || $2=="*"f {print $1 "  " f}' SHA256SUMS > chosen.sha
[[ $(wc -l < chosen.sha) == 1 ]]
curl -fsSL --retry 2 -o "$file" "$base/$file"
sha256sum -c chosen.sha
echo "7f4f9ae0a34fa4b8a52872906e67c48c014c2e1bf50a56381352ef737bbd188c  $file" | sha256sum -c -
# Extract the signed payload without invoking maintainer scripts or installing.
dpkg-deb -x "$file" desktop
launch=$(awk -F= '/^Exec=/{print $2; exit}' desktop/usr/share/applications/*.desktop)
binary=$(basename "${launch%% *}" | tr -d '"')
if ! [[ $binary =~ ^[a-zA-Z0-9._-]+$ && -x desktop/usr/bin/$binary ]]; then
  echo "Desktop launcher not found in the signed package"
  find desktop/usr/bin -maxdepth 1 -type f -printf '%f\n'
  exit 1
fi
export PEERSTEP_APP="$PWD/desktop/usr/bin/$binary"
export XDG_DATA_DIRS="$PWD/desktop/usr/share:$XDG_DATA_DIRS"
export PATH="$PWD/desktop/usr/bin:$PATH"
wk="$PWD/deps/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1"
if [[ -x $wk/WebKitWebProcess ]]; then
  export WEBKIT_EXEC_PATH="$wk" WEBKIT_INJECTED_BUNDLE_PATH="$wk/injected-bundle"
fi
export NO_AT_BRIDGE=1
echo "Verified temporary desktop executable: $binary"
# Xvfb is a software display. Avoid GPU buffer sharing in the web view.
# Leave the browser and application security sandboxes intact.
export GDK_BACKEND=x11 LIBGL_ALWAYS_SOFTWARE=1 OMP_THREAD_LIMIT=1
export WEBKIT_DISABLE_DMABUF_RENDERER=1 WEBKIT_DISABLE_COMPOSITING_MODE=1
export PEERSTEP_EVIDENCE="$root/evidence"
printf '<openbox_config xmlns="http://openbox.org/3.4/rc"><keyboard/></openbox_config>\n' > wm.xml
timeout 175s xvfb-run -a -s '-screen 0 1440x960x24 -nolisten tcp' \
  dbus-run-session -- /usr/bin/python3 -u "$root/ci/gui.py"
