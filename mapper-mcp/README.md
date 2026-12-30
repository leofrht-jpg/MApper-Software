# mapper-mcp

A local [MCP](https://modelcontextprotocol.io) server. It lets an AI assistant read the project open in MApper and run calculations. It cannot edit anything.

This page is for developers. The user guide is [docs/mcp-server.md](../docs/mcp-server.md).

It only sends HTTP requests to the MApper that is already running, at `http://127.0.0.1:8765/api`. It never starts a backend, never opens Brightway files and imports none of MApper's Python code.

## Build and run

Needs Node 20 or newer (the MCP SDK does).

```bash
npm ci
npm run build        # one file: dist/mapper-mcp.js
```

Configure the assistant to start `node /path/to/mapper-mcp/dist/mapper-mcp.js`. The transport is stdio: stdout carries the protocol, stderr the logs, which never hold project contents.

On macOS, MApper ends every process whose command line contains `mapper-backend` when it starts and quits. Never put that text in this server's name or path.

## Desktop extension

```bash
npm run pack:mcpb                     # dist/MApper-MCP_<version>.mcpb
npm run pack:mcpb -- /other/folder
```

`pack.mjs` builds the server, checks that its version is MApper's (`mapper-backend/pyproject.toml`), adds the licence texts of the bundled packages, validates `manifest.json` and packs the file. Only what the script copies gets in. A new tool must also be added to `manifest.json`; `tests/package.test.ts` fails otherwise.

Claude Desktop does not start `node`: it loads the server in its own Node process (24.24.0 in Claude Desktop 20.10192.1). There stdin never ends, and quitting is a SIGTERM on macOS.

## Tests

```bash
npm run type-check
npm test                                   # fake backend, a few seconds
MAPPER_TEST_PYTHON=/path/to/envs/map/bin/python npm run test:e2e
```

The end-to-end test builds the demo project (synthetic data) in a temporary folder, on a free port, and compares every result with direct backend calls. It also checks that no file of the project or of MApper's storage changes. `tests/e2e/backend.py` refuses to start if any data folder is outside the temporary one.

## Rules for changes

- **Requests** go through `src/api.ts`, which accepts a fixed list of routes. Never add `POST /projects/switch` (it creates a project on a misspelled name) or `POST /dsm/systems/{id}/simulate` (it overwrites saved results). A calculation route must check `X-Mapper-Project` before it is added; Monte Carlo, contribution analysis and stock simulation do not.
- **Demo project only.** `ALLOW_ECOINVENT_PROJECTS` in `src/project.ts` is `false` until ecoinvent says that results may go to an AI service. It is a constant on purpose, not a setting.
- **Answers** are built field by field in `src/answers.ts`. Never pass a backend response on. Not allowed: exchanges, activity codes, names or locations of linked activities, contribution trees, details of link fallbacks. The backend's warnings and errors can hold such names, so `src/messages.ts` replaces each with a fixed text.
- **Stage amounts**: the backend uses 1 for a stage that is not given. `src/stages.ts` requires all of them and then checks the ones MApper reports.
- **Fleet runs** block project changes in MApper. The server allows one at a time and stops its own when the assistant disconnects or the process is asked to exit. A process that is ended without a signal it can handle (Claude Desktop on Windows) cannot do that, and the run goes on until it is finished.

| File | What it holds |
|---|---|
| `src/api.ts` | The request function and the list of routes |
| `src/project.ts` | Which project is open, the demo rule, the check before and after |
| `src/stages.ts` | Stage amounts |
| `src/answers.ts` | What an answer may contain |
| `src/messages.ts` | Error and warning texts |
| `src/session.ts` | Results and fleet runs kept in memory |
| `src/tools.ts` | The ten tools |
| `src/server.ts` | Instructions, start and end of the process |
