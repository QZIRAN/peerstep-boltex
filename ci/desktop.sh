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
file=Bolt-Enterprise-1.0.5-x86_64-unknown-linux-gnu.AppImage
for f in SHA256SUMS SHA256SUMS.minisig; do curl -fsSL --retry 2 -o "$f" "$base/$f"; done
# Current manifest key from https://sparcle.app/trust/verify-download/
minisign -Vm SHA256SUMS -P 'RWQBt+ogkSEKs9EHr6yPmogrPedM92bneMQlz4SZS2bpSfzhABNpJ7vk'
awk -v f="$file" '$2==f || $2=="*"f {print $1 "  " f}' SHA256SUMS > chosen.sha
[[ $(wc -l < chosen.sha) == 1 ]]
curl -fsSL --retry 2 -o "$file" "$base/$file"
sha256sum -c chosen.sha
echo "e651bd9d70360d01adb5d4b8ad713fa5d003279236f12e82f894297ce7e0c6cf  $file" | sha256sum -c -
chmod u+x "$file"
"./$file" --appimage-extract >/dev/null
export APPDIR="$PWD/squashfs-root" APPIMAGE="$PWD/$file"
# Xvfb is a software display. Avoid GPU buffer sharing in the web view.
# Leave the browser and application security sandboxes intact.
export GDK_BACKEND=x11 LIBGL_ALWAYS_SOFTWARE=1 OMP_THREAD_LIMIT=1
export WEBKIT_DISABLE_DMABUF_RENDERER=1 WEBKIT_DISABLE_COMPOSITING_MODE=1
export PEERSTEP_EVIDENCE="$root/evidence"
printf '<openbox_config xmlns="http://openbox.org/3.4/rc"><keyboard/></openbox_config>\n' > wm.xml
timeout 175s xvfb-run -a -s '-screen 0 1440x960x24 -nolisten tcp' \
  dbus-run-session -- /usr/bin/python3 -u "$root/ci/gui.py"
