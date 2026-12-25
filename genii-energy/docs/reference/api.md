<!-- Written by `genii-energy reference`. Change the code, not this page. -->

# Endpoints

The running server has the same list with every field under `/api/docs`; `genii-energy openapi` prints it as OpenAPI.

## Auth

|  | Path | Does |
|---|---|---|
| GET | `/api/auth/status` | Whether anybody has set up this installation, and who is signed in. |
| POST | `/api/auth/setup` | Create the first administrator. Only an empty local installation allows it; elsewhere use the command line. |
| POST | `/api/auth/login` | Sign in with e-mail and password. `next` says whether a second factor is still needed. |
| POST | `/api/auth/mfa` | Complete a sign-in with a code from the authenticator app. |
| POST | `/api/auth/mfa/setup` | A new secret. It counts only after a code of it has been entered. |
| POST | `/api/auth/mfa/confirm` | Switch the second factor on with a first code. |
| POST | `/api/auth/password` | Choose a new password. Other sign-ins of the person end. |
| POST | `/api/auth/organisation` | Work for another organisation the user belongs to. |
| POST | `/api/auth/logout` | End this sign-in. |

## Models

|  | Path | Does |
|---|---|---|
| GET | `/api/models` | Models of the organisation with their newest version. |
| POST | `/api/models` | Create a model: empty, from a reference system or from components. |
| POST | `/api/models/import` | A network from another tool: GENII JSON or a MATPOWER case. |
| GET | `/api/models/{model_id}` | A model with one version of its network and what the validation says about it. |
| PATCH | `/api/models/{model_id}` | Rename or archive a model. |
| GET | `/api/models/{model_id}/versions` | Versions with author, summary, digest and maturity. |
| POST | `/api/models/{model_id}/operations` | Apply changes to a version. All or none are made, and somebody else's newer version is never overwritten. |
| POST | `/api/models/{model_id}/draft` | A complete component from the values given so far, with the reason for every other value. Nothing is stored. |
| POST | `/api/models/{model_id}/restore` | Make an old version the newest one. Nothing is lost: it becomes a new version. |
| POST | `/api/models/{model_id}/undo` | Go back to the version before the last change, as a new version. |
| GET | `/api/models/{model_id}/compare` | Components added, removed and changed between two versions. |
| GET | `/api/models/{model_id}/geojson` | Components with a position, for maps and geographic tools. |
| GET | `/api/models/{model_id}/export` | The model as GENII JSON, MATPOWER case, pandapower network, CSV or GeoJSON. |
| GET | `/api/models/{model_id}/assets` | The asset register of the current version, from the relational tables. |
| GET | `/api/models/{model_id}/reviews` | Decisions of named people about versions of the model. |
| POST | `/api/models/{model_id}/reviews` | A named person takes responsibility for the next step of maturity of one version. |
| GET | `/api/models/{model_id}/maintenance` | Planned and finished maintenance of the assets. |
| POST | `/api/models/{model_id}/maintenance` | Plan maintenance of an asset. |
| PATCH | `/api/models/{model_id}/maintenance/{record_id}` | Move a maintenance record on: planned, in progress, done or cancelled. |
| GET | `/api/models/{model_id}/events` | Events of a model, newest first. Each states its mode, such as simulation. |

## Studies

|  | Path | Does |
|---|---|---|
| GET | `/api/studies` | Every study with its inputs, units, limits and examples in words. |

## Agents

|  | Path | Does |
|---|---|---|
| GET | `/api/agents` | The agents, what each answers for and its studies. |

## Runs

|  | Path | Does |
|---|---|---|
| POST | `/api/runs` | Queue a study. The result arrives under the same identifier. |
| GET | `/api/runs` | Runs, newest first, by model, study or agent. |
| GET | `/api/runs/compare` | The same quantities of several runs side by side. |
| GET | `/api/runs/{run_id}` | A run with its result, checks, assumptions and what the validation agent says. |
| POST | `/api/runs/{run_id}/cancel` | Take a run out of the queue, or ignore its result when it has begun. |
| GET | `/api/runs/{run_id}/export` | The result as JSON, or its values and tables as CSV. |
| POST | `/api/runs/{run_id}/series` | Store the curves of a result as time series, marked as simulation. |

## Scenarios

|  | Path | Does |
|---|---|---|
| GET | `/api/scenarios` | Stored scenarios with their runs. |
| POST | `/api/scenarios` | A named study with its inputs and, if wanted, changes to the model that apply only here. |
| POST | `/api/scenarios/{scenario_id}/run` | Run the study of a scenario again, with its changes applied to the current version. |

## Reports

|  | Path | Does |
|---|---|---|
| GET | `/api/reports` | Reports and their state. |
| POST | `/api/reports` | Write a report from finished runs. |
| GET | `/api/reports/{report_id}` | A report without its pages. |
| GET | `/api/reports/{report_id}/{form}` | The report as a web page or as PDF. |

## Demonstrations

|  | Path | Does |
|---|---|---|
| GET | `/api/demonstrations` | Demonstrations that were started. |
| POST | `/api/demonstrations` | Build and study the synthetic system in fourteen steps. |
| GET | `/api/demonstrations/{demo_id}` | The fourteen steps with their state, summary and runs. |

## Conversations

|  | Path | Does |
|---|---|---|
| GET | `/api/conversations` | Conversations of the person, newest first. |
| POST | `/api/conversations` | Start a conversation, with or without a model. |
| GET | `/api/conversations/examples` | Instructions that every study understands. |
| PATCH | `/api/conversations/{conversation_id}` | Rename a conversation, or open or close a model in it. |
| DELETE | `/api/conversations/{conversation_id}` | Delete a conversation. Models and runs that came from it stay. |
| GET | `/api/conversations/{conversation_id}/messages` | Instructions with their replies, plans and the stages they went through. |
| POST | `/api/conversations/{conversation_id}/messages` | Give an instruction in words. The reply arrives under the same identifier. |

## Control centre

|  | Path | Does |
|---|---|---|
| GET | `/api/control-centre/simulation` | The newest plain dispatch of the model, or a chosen result. Empty until one has run. |
| GET | `/api/control-centre/measured` | Stored measurements up to a moment. |

## Series

|  | Path | Does |
|---|---|---|
| GET | `/api/series` | Time series with their unit, mode and source. |
| GET | `/api/series/{series_id}/values` | Values of a series in a period. |
| POST | `/api/series/import` | Two columns of a CSV file. The person who uploads it says where it comes from; it is never marked as live. |

## Connectors

|  | Path | Does |
|---|---|---|
| GET | `/api/connectors` | Data sources, their state and when they were last tested. |
| PATCH | `/api/connectors/{key}` | Switch a source on or off and store its options and key. The key is encrypted and never returned. |
| POST | `/api/connectors/{key}/test` | Ask the source for a little data now. Only this, or an import that worked, makes a connector `connected`. |
| POST | `/api/connectors/{key}/ingest` | Import a feed of a source. |
| POST | `/api/connectors/{key}/send` | Hand the figures of a result to GENII FINANCE or GENII ENTERPRISE. Nothing is ever traded or ordered. |

## Ingestions

|  | Path | Does |
|---|---|---|
| GET | `/api/ingestions` | Imports with rows, quality and address of origin. |

## Emission factors

|  | Path | Does |
|---|---|---|
| GET | `/api/emission-factors` | The factors of the installation, then those the organisation added. |
| POST | `/api/emission-factors` | Add an emission factor with its unit and source. |

## Documents

|  | Path | Does |
|---|---|---|
| GET | `/api/documents` | Files kept with models, reports and imports. |
| POST | `/api/documents` | Store a file. |
| GET | `/api/documents/{document_id}/content` | The file itself. |

## Members

|  | Path | Does |
|---|---|---|
| GET | `/api/members` | People of the organisation, their roles and whether they use a second factor. |
| POST | `/api/members` | Add a person. Someone new gets a password that works once, which is shown only in this answer. |
| PATCH | `/api/members/{user_id}` | Change a role, or reset the password or second factor. The last administrator stays an administrator. |
| DELETE | `/api/members/{user_id}` | Take a person out of the organisation. What they wrote keeps their name. |

## Organisation

|  | Path | Does |
|---|---|---|
| PATCH | `/api/organisation` | Rename the organisation, or require a second factor for everybody or a second person for approvals. |

## Organisations

|  | Path | Does |
|---|---|---|
| POST | `/api/organisations` | Another organisation, separate from this one, with the same person as its administrator. |

## Audit

|  | Path | Does |
|---|---|---|
| GET | `/api/audit` | The record of what happened, newest first. |
| GET | `/api/audit/verify` | Recompute the chain of hashes. |
| GET | `/api/audit/export` | The audit record as CSV. |

## Catalogue

|  | Path | Does |
|---|---|---|
| GET | `/api/catalogue` | What a model can hold, with units and limits, and the reference systems. |

## System

|  | Path | Does |
|---|---|---|
| GET | `/api/system` | How this installation is doing. |

## Health

|  | Path | Does |
|---|---|---|
| GET | `/api/health` | Health |
