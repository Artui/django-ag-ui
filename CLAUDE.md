# django-ag-ui

Serves a Pydantic AI agent from a Django project over the
[AG-UI](https://docs.ag-ui.com) protocol. `AGUIServer` takes the project's tools, stores and
policies and mounts the endpoints: the run itself, and beside it threads, attachments, skills,
routines, connectors, widgets and the rest.

It does not own the agent. The tool registry, agent construction, guard and failure policies,
audit and storage contracts are `django-spec-agents`'; the adapter is Pydantic AI's
`AGUIAdapter`; the event types are `ag-ui-protocol`'s. A change that belongs to one of them goes
there first. Nothing here knows about `django.contrib.admin`: that is `django-admin-agent`.

## Commands

- What CI checks, except the version matrix, the lowest declared versions, the replay job and the
  scan of the history for secrets:
  `make lint format-check test docs-check docs-build && uv run pre-commit run --all-files`
- One test file: `uv run pytest tests/agent/test_agui_view.py --no-cov`. Without `--no-cov` it
  fails the 100% coverage gate, which counts the whole package.
- The whole suite on four workers, as CI runs it: `uv run pytest -n 4`.
- `tests/agent/test_replay_against_client.py` feeds replayed streams to the published
  `@ag-ui/client`. It skips until you run `npm ci` in `tests/fixtures/replay_verify`; in CI a
  skip is a failure.
- After a change to how a run is saved or resumed: `uv run python -m tests.agent.replay`. It plays
  generated sequences, some with a run killed before its save, on this tree and on the last
  release, and names each one that is stored differently. CI plays only a few of them. `--short`
  plays 40 of each kind in about two minutes; a name, such as `plain:213`, prints that sequence and
  the thread each of its runs left, on both trees side by side. The rule and the owner's decisions
  on it are in `docs/stored-threads.md`.

Style, layering, comment length and the like are checks, in `pyproject.toml` and
`.pre-commit-config.yaml`; their messages say what to do.

## Where code goes

- `agent/` runs and streams a run, and holds `AGUIServer`. `config/` resolves the
  `DJANGO_AG_UI` settings once, when an endpoint is built. Each other subpackage is one feature's
  endpoints.
- A dataclass or Protocol goes in the `types/` folder of the subpackage that uses it, apart from
  the code that acts on it. An enum or constant that more than one module needs goes in
  `constants.py`.
- A helper used by one file stays there with a leading `_`. One shared by several files goes in
  the `utils.py` beside them.
- The root `__init__.py` is the public surface. Put a new name in its `__all__`, and
  document it on `docs/api.md` or the page of its feature.
- A module that only re-exports, such as `agent/agui_view.py`, is a released import path, so it
  stays. New code imports the module that defines the name, and `monkeypatch` has to patch it
  there. `tests/test_old_import_paths.py` lists what each one must keep.

## Collaborators and state

- **A collaborator is an object passed to `AGUIServer`, never a dotted path in settings.**
  Settings hold plain values. `check_removed_settings` refuses a key nothing reads, so a new
  setting is also added to its `_KNOWN_SETTINGS`.
- **State lives on instances.** A project may mount several servers with different tools, so
  nothing mutable sits at module level. What one run shares with its tools travels in a
  `ContextVar`.
- **`import django_ag_ui` must work before Django has loaded its apps.** A module that reaches a
  model is imported inside the function that needs it, and so is one that needs an extra, such as
  `django_spec_agents.spec_tools`.

## Security

- **`destructive=True` on a server tool does not stop it.** It runs mid-stream, before the browser
  hears of it, and on its own the flag only informs the model. `TOOL_GUARD` is what holds a call for
  approval, and it is off by default. Do not write docs that suggest otherwise.
- **The guard reads four ways of declaring a mutation**, listed under `TOOL_GUARD` in
  `docs/configuration.md`. The same spec declares it differently in process and over MCP, so
  reading fewer would drop the gate when a project changes transport.
- **An exception's text stays on the server.** With `INCLUDE_DETAIL` off, the default, neither the
  model nor the `RUN_ERROR` event carries it. An event built from `str(exception)` leaks it.
- **An unstated `csrf_exempt` means exempt, with a warning**, because clients that send a bearer
  token are supported. The views that set `csrf_exempt is True` check CSRF unless told not to.
- **`require_authenticated` defaults to true, and one request policy covers every endpoint.** A
  new view takes the same arguments as its neighbours and gets them from `AGUIServer`.

## Decisions that look like mistakes

- **Private Pydantic AI names are imported** (`pydantic_ai.ui._utils`,
  `pydantic_ai.ui.ag_ui._utils`, `pydantic_ai.ui._adapter`, `pydantic_ai._cancel`), because no public name offers the
  same thing. `upstream-drift.yml` runs the newest versions each week and is what notices a move.
- **An `async def consume` on a throttle is refused at construction**: the hook is called
  synchronously, off the event loop.
- **The failure policy logs to `django_pydantic_agent.failure`**, a package that no longer exists.
  Projects configure `LOGGING` by that name.
- **No dependency on a sibling has an upper bound.** The `lowest declared versions` job runs the
  oldest declared versions on each PR, and `upstream-drift.yml` the newest each week.

## Tests

- When several checks can refuse the same input, choose an input that only the check under test
  refuses, and assert its message.
- Coverage sees `if a and b` as one branch. Have a test that fails without each condition.
- `tests/fixtures/subagent_progress_stream.json` is recorded, not written:
  `scripts/generate_subagent_fixture.py` makes it, and a test compares the two. The schemas in
  `tests/fixtures/contract/` are what a client may rely on, so changing one changes the wire.

## Types

- `Any` only where the type really is open: Django, Pydantic AI, or an object of an optional
  extra. A dataclass rather than a `dict[str, Any]` for a value of our own.
- Give a tool typed parameters and a typed return. An untyped one still registers, but the model
  is told no type for its parameters, and nothing reports it.

## Dependencies and releasing

- A floor is stated in `pyproject.toml` (for `django-spec-agents` in the dependencies, three extras
  and the dev group), and `docs/installation.md` states each core one again. Raise them together.
- A merge to `main` publishes only when the version in `version.py` has no tag yet. A release is
  a PR from `release/X.Y.Z` that includes `make release-bump VERSION=X.Y.Z`.
- If a release job fails, re-run it, whichever step failed. Never push the tag by hand: it stands
  for a finished upload, so the re-run would never make one.
- PyPI trusts the workflow file `release.yml` and the environment `pypi` by name. Renaming either
  breaks the next release, and no check here fails first.
