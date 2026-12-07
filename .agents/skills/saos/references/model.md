# Choose and approve the model

The outcome of this stage is an approved model description: a structure chosen for stated reasons, built with sourced materials, whose fingerprint the round gate will compare against.

## Build the model

Models are built, saved, described and approved on rtc, like every stage before delivery; the model page then shows the meridional section drawn from the viz data, the same one the workflow window shows. A surface type or setting rtc cannot trace comes back in `backend_switch`, as `to: zos` with the reason on the command that built or loaded the lens and as `stayed` on later ones: the lens then computes on OpticStudio, and you tell the user which item caused it ([session.md](session.md#two-backends-in-one-daemon)). Find out before you build: `uv run saos backends` gives the status of every surface type, aperture, field type, solve and setting on rtc, and `uv run saos backends --prescription <file>` judges the prescription you wrote (`--lens <file>` an existing `.zmx`), naming under `refused` what would move it to OpticStudio.

- Build or import through `lens build`, `lens load` and `lens save`. Commands use native `.zmx` files (`lens build --as start.zmx`) in OpticStudio 24.1 line format, whichever backend saves them.
- Keep sourced materials and mechanical semi-diameters (`lens set --param mech_semi_diameter`) in the model; the interference check uses the parts' outer edges.
- Give surfaces what the model needs with `lens set`; hard limits belong in the demand.
- When the demand has a temperature range, declare it with the prescription's `thermal` block or `ctx.make_thermal` (`uv run saos lens build --help config`). The temperatures are part of the approved structure, the barrel's expansion is one number for every surface, and delivery needs no conversion. rtc takes Standard and Even Asphere surfaces here; other types go through `lens build` on OpticStudio.
- `opt local`, `opt hammer`, `opt global`, rtc `opt escape` and scans run before the first approval, so you can converge and ramp a candidate here. Rounds wait for the approval. Once a model is approved, a lens whose structure differs is refused until a new approval.

## Set the aperture and mirrors as the real system does

These are part of the approved structure, so settle them with the form. Formats: `uv run saos lens build --help system`.

- **Variable focal length, fixed F-number:** use `image_f_number` (`EPD = EFL / F#` on an infinite-conjugate lens), so the entrance pupil scales with the focal length as radii and thicknesses vary during optimisation; do not emulate this with `float_by_stop` and a stop semi-diameter variable.
- **A physical iris or mount sets the beam:** use `float_by_stop`, where the stop's semi-diameter defines the system aperture. Give the stop an explicit circular aperture if it must also clip rays. Its semi-diameter may be a variable (`opt vary --param semi_diameter`); put the F-number requirement in the merit function, or the optimiser buys image quality by closing the iris.
- **A coaxial reflective or catadioptric form:** Standard mirrors, negative thicknesses after a reflection, and decentred circular obscurations or rectangular apertures for holes and supports.
- **A beam that clips off axis by design:** `fields.vignetting` describes it at launch.

Check the aperture, aiming and mirror combination against `uv run saos backends`. Inspect the lens-specific `computed_by` for unreconciled paths. When the model requires a refused setting, use OpticStudio for stages 1 to 3 (`backend_switch.stayed`) and tell the user why it holds a licence. rtc's wavefront operands refuse curved mirrors in a tilted or decentred lens (coaxial mirrors and flat folds compute), and the wizard defaults to wavefront: for such a form on rtc, set its `data` to `SpotRadius`.

## Choose a starting form

First list what the user fixed (element count, which parts move, positions, surface types, materials) and what they left free; "redesign L1 and L2" fixes the count and leaves the forms and positions free. For whatever is free, generate starts from sourced designs scaled to the demand rather than recalling forms from memory, or synthesise them paraxially. Search by the quantities that set the form: for an imaging lens the patent library's field, f-number, band, element count and power signs; for other forms the conjugates, NA or étendue, magnification, band and the space available, in the library's starts, papers and makers' catalogues. Use the most demanding of them to choose forms, and inspect first-order and third-order predictions before investing in optimisation. There is no candidate quota; a clearly suitable form may be used directly, with the reason in the model notes. Only a structure fixed in every part skips the search: show the user's reason and your feasibility verdict.

Record each search in the model notes' `exploration.searches`, a null result included (library, query, hits, why you took or left them); an entry is a query you ran (`saos.starts.patents.search`, `saos.starts.library`, `saos.library.find`) and the hit count it returned, not a place you looked through by hand, and the parts the user fixed in `exploration.fixed_by_user` with their words (format: `uv run saos lens describe --help`). A description with neither carries a warning on its page, and approving it anyway is recorded as `exploration_missing`, which an autonomous job's report lists. On the 2026-10-30 fibre zoom job, "redesign L1 and L2" was read as a prescribed structure, the notes said "no structure search", and the start came from slow optimisation instead.

In a job script, `saos.starts.patents.search` finds patent examples, `saos.starts.generate` turns them or library starts into prescriptions with a `prepare` script for the merit ([merit.md](merit.md)), `saos.starts.screen` runs them, and `saos.starts.scale_prescription` scales your own (`uv run saos api saos.starts.generate`, `saos.starts.patents`). The source examples do not establish a form's physical limits. Patent glass codes become model glasses, which `ctx.GlassExpert` replaces before delivery ([rounds.md](rounds.md#choose-an-expert)).

Scale every start to the demand and the feasibility estimate, not to wherever its source happened to sit. A start scaled to a smaller target because it is easier there changes a directional objective, which is the user's trade (SKILL.md, stop and ask).

Search at the demand's own specification first, and prefer starts at least as demanding (as fast and as wide for an imaging lens; as high an NA or étendue otherwise). Reducing what a form carries is safe; asking it to carry more is where forms fail. When the query finds nothing, record that hit count, then loosen it and record each loosening: a slower or narrower start found this way must be [ramped](#ramp-a-start-that-falls-short), and a form with far fewer elements than the nearest examples needs a reason in the notes.

## Ramp a start that falls short

A start slower or narrower than the demand does not go straight to the full specification. Optimise it at the aperture and field it can hold, then raise them in steps and let each step converge before the next. Fast systems may start on one wavelength. The steps live in `explore/` and are never the demand; judge only the full specification. The last step that still converged shows what the form can do, which is your evidence for adding an element or changing the form.

Split a positive element into a doublet with the same total power, or use `ctx.AsphereExpert` as below, when higher-order aberration stops a step.

## Screen candidates on equal terms

Screen in three passes, each with the same budget, checks, sampling and prepare script for every candidate in it:

1. No optimisation (`stages: []` in a `candidates` plan of `saos scan`): does it trace and fit together?
2. A short stage: drop what is hopeless. A timeout is normal here, so this pass eliminates and does not choose.
3. Survivors to convergence (a longer stage, or `opt local` on the kept lens, until `stopped_by` is no longer `timeout`): this pass chooses.

The unoptimised pass only shows whether a start traces and fits together; choosing on it is not screening. On the AR-glasses job, a form picked because it alone traced cleanly absorbed half an hour of optimisation before being dropped. Compare candidates after the short stage by shortfall, and list each one's directional objectives next to the feasibility estimate.

Shortfall ranks candidates against each other; it does not say any of them is good. Read each row's `reach_blocking` and `stopped_by` too. `verdict: valid` only means the candidate traces and fits. If every candidate is blocked after converging, the search failed: go back to the starting forms rather than taking the least bad. Before you blame a form, check the merit function weighs what the demand judges (rim rays, all fields, one dominant row).

Read here, for each candidate, the quantities that follow from powers, indices and materials alone, since no optimiser or asphere removes them: the Petzval sum and lateral colour on any form that images (`prediction.third_order` in each scan row has the Petzval term, FCUR; `ctx.seidel()` on a kept lens adds lateral colour, W111, on rtc; with a mirror in the form rtc refuses the Seidel table and terms, so take the Petzval sum from `PETC` and lateral colour from the chief ray's image height `REAY` across wavelengths), and the étendue and conjugate distances on any form. A form locked on them needs a different power layout or material ([diagnosis.md](diagnosis.md#which-variables-move-the-target)). The night-vision job found this 18 minutes after its first round, when the same check on the screened candidates would have rejected the form.

- The verdict per candidate is valid, invalid within budget, or not evaluated because of a material or computation failure; material failures stay distinct from connection and UI failures, which propagate.
- Equal fingerprints count once. Keep budget-limited candidates and record `RuntimeWarning` counts; zero warnings does not establish validity, because check scripts can suppress them.
- Plans, input copies, the prepare copy and structure descriptions are sealed. The model page shows prediction and screening records matched to the current model by fingerprint; missing, stale or unmatched comparisons are warnings, not gates.

## Cheapest process first, costlier versions to compare

Converge first with the cheapest process the demand allows, then add costlier freedoms one at a time, each as a version of its own that the cheaper ones stay next to. For refracting elements that means every surface spherical first: optimise to convergence and save that lens with `ctx.save_as`; it is the spherical version, and it stays on record whatever comes next. The same holds for the other costly freedoms (a free-form or diffractive surface, a decentred element, an extra configuration). Go straight to the aspheric version only when the user asked for aspheres, the feasibility record shows the element count and length exclude a spherical form, or every element is moulded so an asphere costs nothing extra; write which one in the model notes. Aspheres cost money and can hide a form that is wrong: on the night-vision job, six aspheric surfaces took the spot from 358 to 280 µm against a 13 µm limit.

Then name the largest residual ([diagnosis.md](diagnosis.md#which-variables-move-the-target)) and take the matching step, converging again after each:

| Largest residual | Next step |
|---|---|
| Axial or lateral colour, secondary spectrum, and it is what blocks [the reach gate](#the-reach-gate) | `ctx.GlassExpert` on the surfaces that matter, `max_seconds` 120–180; the merit must weigh colour over several wavelengths. If colour does not block the gate, leave glass to [the end of the rounds](rounds.md#choose-an-expert) |
| Field curvature from the Petzval sum | A new power layout (separate positive and negative power), choosing indices by hand |
| Spherical, coma, astigmatism, with the demand allowing aspheres | An aspheric version, below |
| Still blocked after these | A new form or more elements |

A glass search is slow, since every trial re-optimises: on CODE V it took 210 s for a doublet whose merit fell 0.9 %, and 1020 s for a six-element patent lens. Glass choice is not part of the structure, so it needs no new approval. On several configurations the search runs on the rtc instance and compares over all of them, including how the new glass expands; on OpticStudio it refuses, and a surface whose glass changes between configurations refuses on either, so choose those by hand and record why.

An aspheric version adds to the spherical one and never replaces it. Run `ctx.AsphereExpert(surfaces).rank()` on the converged spherical version, using the same merit function, since the ranking reads the merit rows and means little on an unoptimised start. Give it only the surfaces that can be made aspheric, with their slope limits. The ranking is a first-order estimate, so when surfaces rank close, try each and compare after optimising. Convert the fewest that help with `.run(nas)`, converge, and save it as its own lens. Options: `uv run saos exec --help experts`. Field curvature from the Petzval sum and colour never go to an asphere.

Put both versions in the model notes' `exploration`: the value of each `must`, the number of aspheres and the gap to the pass lines. In an interactive job the user chooses. In an autonomous job take the spherical version if it passes the reach gate, otherwise the version with the fewest aspheres that passes. Describe and approve the chosen lens.

## The reach gate

`lens describe` measures every `must` and records how far each is from its bound; `reach_blocking` in `scan` rows and round briefs uses the same rule. A `first_order` must that is not met, or any other `must` 5 times off or more, blocks.

In an autonomous job `lens approve` refuses a blocked model, a `must` without a `class`, or a description that measured no `must`. Optimise to convergence, ramp, change the form, or add elements. A quality `must` between 5 and 10 times off also passes on evidence: when a diagnosis names the mechanism behind the gap and a step that removes it (an element to add, a surface `ctx.seidel()` shows carrying the aberration), write that with its expected gain in the notes' `reach_evidence`, citing the scan or `explore/` file, and describe again. Ten times off or more, and any `first_order` miss, stays refused. When no structure passes within the budget, stop: write the best structure's gaps and what the demand would need to `explore/feasibility/README.md`, run `uv run saos stop --job J --reason "<the gaps, citing scans/NNN>"` and `uv run saos report --job J`, which works without rounds and names no lens, then `uv run saos ui notify` the result. Do not weaken the demand on your own or keep optimising a blocked form. A structure the demand prescribes is recorded and not refused, since nothing else may be tried.

In an interactive job the page and window show the gaps, and the user's approval overrules the gate.

The 5 and the 10 are judgements, not laws. No published rule gives a number; in saos's own ledgers 2 of 5 samples between 5 and 10 times off later passed, and none of 6 above 10 times did.

## Choose resins

Consider a resin when the demand or the structure needs moulded aspheres, low weight or low cost. `SAOS_RESIN_INPROD` holds the in-production optical resins and plastics. Decide first which elements are resin, then search them separately from the glass: `ctx.GlassExpert([resin surfaces], catalogs=["SAOS_RESIN_INPROD"])` and `ctx.GlassExpert([glass surfaces], catalogs=["SAOS_CDGM_INPROD"])`, or `opt vary --catalog` per surface. Never put both in one `catalogs` list: the anomalous-dispersion fit runs over the whole list, so on a test doublet 30 of 33 resins were flagged anomalous, real anomalous glasses fell from 61 to 37, and the search cemented a resin to a glass for a 1.2 % better merit. It judges only the merit, so pass what it cannot see as `feasible(ctx, surface)`, such as a temperature check, or `candidate_filter`. Create the catalog with `python <library>/glasscat/inprod.py` (`uv run python` in a checkout) if it is missing, `<library>` being the directory `saos skill` reports. What it leaves out (`excluded`, `gaps`) and what no catalog tells you (`not_covered`: water absorption, birefringence, moulding shrinkage; check the maker's data) are in `<library>/glasscat/manifest.json`; a wide temperature range must be judged by the checks, because resins move far more with temperature than glass.

## Record material sources

Shared reference data (materials, coatings, thermal dn/dT, mechanics, glass catalogs, patents, starts, microscope objectives) is read through `saos.library`, starting from `library.catalog()` (`uv run saos api saos.library`). Inspect the library's JSON metadata (`manifest.json` / `catalog.json` / `materials.json` / `dndt.json`) for versions, source grades and limits.

Every material needs a source in `sources/materials.yaml` (format: `uv run saos api saos.materials_record`, fields as in `<library>/materials`). The model page distinguishes source found, data complete, backend supported and actually loaded; without the record, "source found" is unknown. A model glass (`nd`/`Vd` only) is fine for exploration; rounds and reports mark it as not deliverable.

## Describe the model

Write `notes/model-NNN.json` (format: `uv run saos lens describe --help`): what each surface is, the environment you declare (sample, media, bought-in parts), assumptions, first-order reasoning, why this form, and `next_budget` (`max_seconds` and `plan`). Run `uv run saos lens describe --job J --notes <file>` and show the user the four sections of the page: choice, requirements, validity and budget. Before asking them to review, run `uv run saos ui notify --job J --message "..."`.

## Approval and what counts as a structural change

In an interactive job the user approves in the window, in the conversation or through your ask-user tool ([need.md](need.md#confirm-and-set-up-the-window) has the channels); the window opens the page and records the approval with the fingerprint, `shown_sha`, unknowns and warnings shown. In an autonomous job, `uv run saos lens approve --job J --model models/NNN-<lens> --reason "<the search, the screening, the first-order numbers>"` records the same with your reason. Approval does not certify unknown computations. Rounds refuse a lens whose structure matches no approved description, so a structural change later needs a new description and approval.

The approved structure is what `saos round` compares against:

- **Structure (needs a new approval):** surface types, the class of medium (air, glass, mirror), aperture types, the stop, a flat Fresnel substrate or a tilted surface, and the system settings (system aperture type, its value except under float by stop size, where the stop's semi-diameter is yours to change, telecentricity, ray aiming; fields and wavelengths may gain points at the end). In a non-sequential system: each object's type, reference object, Inside Of and medium class, and sources and detectors in full except their ray counts. Check conditions are part of the model too: the number of configurations, each multi-configuration row's operand and parameters, TEMP and PRES, environment temperature and pressure, apodization, polarization, the coating file and afocal units.
- **Yours to change:** radii, thicknesses, conics, polynomial terms, tilt angles, aperture sizes, other multi-configuration values (zoom spacings and the like), glass choice and the coatings of surfaces this design makes. Glasses and coatings are recorded with every round.
- **Environment surfaces** are locked further: material, coating, radius, conic, apertures and tilts; environment objects also their parameters, position and volume physics.

Approving a structure that differs under the round comparison (beyond appended field or wavelength samples), or a changed environment declaration, needs a rebuild reason: write it in the notes' `rebuild_reason`, which the page shows and the window records (the button stays disabled without it); the fallback takes `--rebuild-reason`. An intact earlier approval of the current structure remains usable even if a later description is unapproved. Damaged approval records are skipped and their paths shown; pre-seal records stay readable as `legacy_unsealed` and must never be given manufactured seals.
