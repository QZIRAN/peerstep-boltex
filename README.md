# Peerstep

Should CI change first, or must two packages move together? Ask this personal Boltex app before you change a lockfile. Each comparison reads two release manifests directly from the public npm registry. You provide the versions. Peerstep never opens your checkout.

**Linux test status.** The official 1.0.5 desktop in the [isolated Ubuntu test](https://github.com/QZIRAN/peerstep-boltex/actions/runs/50510234776) rejected the personal pack at import with `not_a_pack`. The official CLI and both archive readers validated the file before selection. No successful desktop run is claimed. The CLI-generated listing shows command execution only. The YAML and release notes describe the additional registry requests. Read both before approving.

## Intended workflow in Boltex

Start with a clean desktop running Boltex 1.0.5, personal packs allowed, Python 3.9+ on PATH (`python` on Windows, `python3` elsewhere), and HTTPS access to registry.npmjs.org. Read the scripts before approving any personal pack.

1. Drop `peerstep.boltpack` on the launcher or Boltex Apps. Review the personal signer and tier 3 command permission. Confirm install, then open Settings → Boltex Apps → Apps on this device. Expand Peerstep and select Review and accept.
2. Run `=peerstep plan vite`. The starting pins are Node 20.18.0 and Sass 1.68.0. Select Node to see why the Vite 7.0.0 upgrade fails. Open the first row for the matrix. Press Left, then open **Recheck with proposed pins** to try Node 20.19.0 and Sass 1.70.0.
3. Run `=peerstep plan react`. Select React, then recheck with the proposed pin. React 19 fits the target but falls outside the old range. Keep both changes in one revision.

These shortcuts set inputs only. All results come from npm on a fresh run. Look for the UTC fetch time. Boltex can reuse recent lists for five minutes. The two-minute desktop target still needs a timed real-device run.

## Bring a public upgrade

```text
=peerstep plan PACKAGE FROM TO NODE [peer=version,peer=version]
=peerstep plan vite 6.3.5 7.0.0 20.18.0 sass=1.68.0,less=3.0.0
=peerstep matrix @vitejs/plugin-react 4.4.1 5.0.0 22.12.0 vite=6.3.5
```

Use exact stable triples and up to 12 peer pins. Avoid private package names. Type `=peerstep` for the example menu. If a query is too long for a drill token or uses underscores, replace `plan` with `matrix` directly.

| Order | Decision |
| --- | --- |
| First | Find a published version in the overlap at or above the shared floor. Test it with the old release before upgrading. |
| Together | A split upgrade would cross incompatible ranges or the proposed pin already fails the old release. Verify the pair together. |
| Keep | The supplied pin meets the target. Check CI and release notes. |
| If installed | Enter the optional peer's pin if it is installed. |
| Review / Inspect | No reliable automatic decision. Check the raw release manifest and your resolver. |

A range floor is a mathematical bound. It may have no published build. Where possible, a second query rechecks calculated lower bounds without downgrading a supplied pin. Confirm that those releases exist before using them. The app tests declared Node and direct peers only. It cannot establish transitive compatibility, runtime behavior or a successful install. Unsupported ranges such as prereleases go to review. Missing fields stay undeclared. At most 44 constraints are compared. A deprecation flag on the target overrides the verdict.

## Data and permissions

Two concurrent anonymous HTTPS GETs send the public package name and exact releases to registry.npmjs.org. Node and peer pins stay local. Direct TLS, no redirects, 5-second socket timeout, 1 MiB per response and an 18-second launcher deadline. No token, package installation, external command from the script, project scan, clipboard access, background worker, telemetry or app cache. The manifest declares GET access to the npm registry. Boltex can keep launcher history. [Desktop guidance](https://github.com/SparcleHQ/bolt-apps/blob/main/docs/using-bolt-apps.md) describes OS sandboxing in 1.0.0. Earlier builds run scripts with your account's permissions. Treat the script as privileged and review it before approval.

The official checker requires its pinned Python kit. Version 0.3.11 is included unmodified for schema validation and JSON output via `kit.emit`. The two `verify` warnings refer to the kit's unused keychain helper and a URL example followed by an escaped newline in an embedded comment. Peerstep never calls the secret helper. The kit's source modules are embedded locally by the official flat vendor command. No downloaded code runs.

## Rebuild from source

From the repository root with Node 18+ and Python available, use the [official toolkit](https://github.com/SparcleHQ/bolt-apps/tree/ef14265c0bc314514f5bffd8a0f490b27ece7ab7) at the pinned revision below. This example uses a new disposable key outside the repository. Keep it private. For a replacement pack, use your original signing key and a higher version.

```sh
git clone https://github.com/SparcleHQ/bolt-apps.git ../peerstep-tools
git -C ../peerstep-tools checkout ef14265c0bc314514f5bffd8a0f490b27ece7ab7
node ../peerstep-tools/toolkit/bin/bolt-apps.mjs lint peerstep --personal
node ../peerstep-tools/toolkit/bin/bolt-apps.mjs check peerstep
node ../peerstep-tools/toolkit/bin/bolt-apps.mjs verify peerstep
node ../peerstep-tools/toolkit/bin/bolt-apps.mjs keygen --out ../peerstep-private.pem
node ../peerstep-tools/toolkit/bin/bolt-apps.mjs pack peerstep --personal --notes "Runs Python and sends the public package name and two releases to registry.npmjs.org via HTTPS GET. Node and peer pins stay local." --key ../peerstep-private.pem --out peerstep.boltpack
node ../peerstep-tools/toolkit/bin/bolt-apps.mjs verify peerstep.boltpack
python -I -B test_plan.py
python -I -B test_live.py
```

The final command makes real public requests. Use `python3` if needed. Offline checks use reduced registry fields captured 2026-12-19 under `peerstep/fixtures`. They are excluded from the pack. Script tests alone cannot verify the launcher.

## Credits and status

Developed with substantial OpenAI Codex assistance in design, implementation, testing and documentation. This independent project is unaffiliated with npm or Boltex. Peerstep is released under Apache-2.0. The [upstream kit](https://github.com/SparcleHQ/bolt-apps/tree/ef14265c0bc314514f5bffd8a0f490b27ece7ab7) retains its own NOTICE under the same license. The license does not cover Boltex, third-party trademarks or registry metadata. See [npm range syntax](https://github.com/npm/node-semver#ranges) for the full grammar.
