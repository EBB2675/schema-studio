# Schema Studio

Schema Studio is a static schema browser and editor built with React Flow. It runs entirely in the browser and is published on GitHub Pages. Schema snapshots are generated at build time; a Pyodide worker handles graph expansion, edits, and LinkML exports locally.

Supported schemas are NOMAD simulations, NOMAD measurements, and BAM masterdata v0/v1. The v1 profile follows a draft branch. Profiles without released modules are shown as unavailable.

## Use the app

Choose a schema and class, or start with an empty canvas. Inspect and edit UML classes, expand subclasses, move cards, and use Arrange or Fit to view. The diagram supports four layout directions, light and dark color themes, and mobile panels.

Edits, audit history, workspace selection, and card positions stay in browser storage. Export the edit log to keep a portable backup; import it to resume elsewhere. Diagrams can be exported as PNG/PDF, and schemas as JSON or LinkML YAML. Snapshot updates are picked up when the site is rebuilt.

## Local development

Requirements: Node.js 24, Python 3.11+, and uv.

```sh
uv sync --locked --python 3.11
npm --prefix web ci
```

Prepare the isolated environments used to extract each schema:

```sh
uv sync --locked --project environments/nomad-simulations
uv sync --locked --project environments/nomad-measurements
uv sync --locked --project environments/bam-masterdata
uv sync --locked --project environments/bam-masterdata-v1
```

Build snapshots and browser Python assets for the Vite development server:

```sh
uv run python scripts/build_snapshots.py --out web/public/data --graphs
node web/scripts/copy-pyodide.mjs web/public
npm --prefix web run dev
```

The development server serves the same static application. Python is used only for snapshot preparation and tests; it does not serve requests.

## GitHub Pages

Set the repository's Pages source to **GitHub Actions**. `.github/workflows/pages.yml` calls the reusable `.github/workflows/production-validation.yml` workflow: fixture-based CI runs first, followed by upstream schema refresh, the frontend build, production snapshots, and Chromium smoke tests of the complete `web/dist` artifact. Only a successful validation uploads the Pages artifact; the separate deployment job configures and publishes Pages. Deployment runs on pushes to `develop`, published releases, nightly at `03:00 UTC` (subject to GitHub scheduling delays), or manually.

`web/.env.pages` sets the project URL prefix to `/schema-studio/`. Change `VITE_BASE_PATH` for another repository, or use `/` for a user/organization root site. Assets, snapshots, and Pyodide resolve relative to this prefix.

Saved edits live in the browser's local storage, under keys that include this prefix, so two Pages sites on the same `github.io` domain keep separate edits. Edits saved by an earlier version, before the keys included the prefix, are picked up automatically. If a tab of Schema Studio was open during an update, download your edits from it (History → Download edits) and load them in a new tab (Load edits): edits saved in that old tab after the update are not shown in new tabs.

To prepare the same artifact locally:

```sh
npm --prefix web run build:pages
uv run python scripts/build_snapshots.py --out web/dist/data --graphs
npm --prefix web run preview -- --host 127.0.0.1
```

Open the preview at `/schema-studio/`. Always generate snapshots after the build, because Vite clears `dist`.

## Verification

```sh
npm --prefix web run lint
npm --prefix web run test:run
uv run pytest api/sources/tests extractor/tests
npm --prefix web run build:pages
```

The Python suite includes snapshot generation from fixtures and CPython/Pyodide parity. Tests marked `slow` require the real schema environments and can be run with `uv run pytest -m slow`.

### Browser smoke tests

The smoke suite serves the production build at the Pages base path using a fresh Chromium context, the real Web Worker, and Pyodide. It opens every available schema profile and checks class creation, reload, undo, backup restoration, and PDF download. CI uses checked-in extraction fixtures; Pages runs the same tests with the actual generated snapshots before upload.

For a local fixture-based run, after installing the development dependencies:

```sh
npm --prefix web exec -- playwright install chromium
npm --prefix web run build:pages
uv run python web/e2e/build_fixtures.py --out web/dist/data
npm --prefix web run test:smoke
```

To test real snapshots, use `scripts/build_snapshots.py --out web/dist/data --graphs` instead of the fixture builder. The fixture builder refuses to overwrite a nonempty data directory. Rebuilding the frontend clears `dist`, so generate data afterward.

The test runner starts and stops its own preview server on port 4173 and does not reuse an existing server. Failed tests retain screenshots, traces, and browser diagnostics in `web/test-results/`; the HTML report is in `web/playwright-report/`. CI uploads these on failure for seven days. Browser installation on Linux CI includes system dependencies (`playwright install --with-deps chromium`); see the [Playwright CI guide](https://playwright.dev/docs/ci).

### Manual production validation

In **Actions → Production validation → Run workflow**, select the branch to validate. For PR #172, select `fix/class-focus-viewport`. GitHub exposes manual dispatch once this workflow exists on the default branch (`develop`); the selected branch must also contain the workflow.

This runs the same reusable CI gate and production build job used by the nightly deployment, with freshly resolved upstream schemas. It does not configure or deploy Pages, and it has only `contents: read` repository permissions. The Pages caller requests a Pages artifact through the reusable workflow input; manual dispatch does not expose that input. Use **Production validation**, not **GitHub Pages**, for a validation-only run.

The `production-schema-revisions` artifact retains the application commit, all four resolved schema lockfiles, and the generated snapshot index for seven days, including after a failure (the index is present only if generation finished). On browser failure, `smoke-production` contains the same report, screenshots, traces, and browser diagnostics as deployment validation. The refreshed locks are build inputs, not committed dependency updates.

### Fixture CI versus the production build

The production workflow first runs the regular CI job unchanged. Its subsequent build differs as follows:

| Area | Regular CI (`ci.yml`) | Production build (manual and Pages) |
| --- | --- | --- |
| Job budget | 25 minutes for lint, unit tests, fixture build, and smoke tests | 60 minutes for refresh, full build, and smoke tests, after the CI gate; Pages deployment has no explicit job timeout |
| Runner and setup | `ubuntu-latest`; checkout/setup-node v4; setup-uv v10.2.0 | `ubuntu-latest`; checkout/setup-node v7; same setup-uv version |
| App dependencies | `uv sync --locked --python 3.11` and `npm --prefix web ci`; Node 24 | Identical locked app and frontend installs and language versions |
| Schema dependencies | No schema environments installed; checked-in extraction fixtures | `uv lock --upgrade-package` for each tracked schema package, then `uv sync --locked` in each of four Python 3.12 environments |
| Tracked schemas | Fixture data for nomad-simulations, nomad-measurements, and bam-masterdata v0 | Latest nomad-simulations `develop`, nomad-measurements `main`, bam-masterdata `main` (v0), and `computation-schema-draft` (v1) |
| Caches | npm cache keyed by `web/package-lock.json`; setup-uv defaults | Same npm cache; explicitly enabled uv cache tracks the app and environment lockfiles |
| Snapshot command | `uv run python web/e2e/build_fixtures.py --out web/dist/data` | `.venv/bin/python scripts/build_snapshots.py --out web/dist/data --graphs` |
| Snapshot content | Production writer/converter with mocked discovery/extraction and fixture source metadata; three profiles | Real extraction from refreshed environments, all supported profiles and modules, real source commits; includes draft-profile availability metadata |
| Extraction timeouts | Fixture generation bypasses real schema discovery/extraction | 60 seconds per schema-info subprocess; 300 seconds per extraction subprocess by default |
| Snapshot cache environment | No workflow override for `SCHEMA_STUDIO_HOME` | Snapshot step sets it to `${{ runner.temp }}/schema-studio-home` |
| Build configuration | `npm --prefix web run build:pages`: TypeScript, Vite Pages mode, copied Pyodide assets | Identical; both build first, then write snapshots and precomputed graphs into `dist/data` |
| Browser tests | `npm --prefix web run test:smoke` over fixture snapshots | Identical test file and assertions over the complete production snapshots |
| Diagnostics | `smoke-ci` on failure, retained seven days | `smoke-production` on failure plus resolved revisions, retained seven days |
| Publishing | None | Manual validation: none. Pages caller: upload only after passing smoke tests, then a separate deploy job |

Schema refresh targets the named schema packages; transitive dependencies may also change when required by their new constraints. Neither workflow overrides `SCHEMA_STUDIO_EXTRACTOR_TIMEOUT_SECONDS` (or its legacy alias, `SCHEMA_UML_EXTRACTOR_TIMEOUT_SECONDS`), so production uses the default extraction timeout.

Both builds load `web/.env.pages` (`VITE_BASE_PATH=/schema-studio/`) and run under GitHub's `CI=true`. Neither workflow overrides the browser configuration. Both install Chromium with `npx playwright install --with-deps chromium` and run one worker with no retries. Each test has a 120-second limit; expectations, actions, navigation, and preview-server startup each have 30-second limits. The sidebar edit assertions explicitly allow 60 seconds in both runs. Both serve a fresh preview on port 4173 at the Pages base path and use the real Web Worker and Pyodide. The fixture builder also enables precomputed graphs internally, so `--graphs` is not a production-only behavior.

See [REPO_GUIDE.md](REPO_GUIDE.md) for the source structure and [PLUGIN_RULES.md](PLUGIN_RULES.md) for adding a schema profile. Contributions follow [CONTRIBUTING.md](CONTRIBUTING.md); the project is licensed under [MIT](LICENSE).
