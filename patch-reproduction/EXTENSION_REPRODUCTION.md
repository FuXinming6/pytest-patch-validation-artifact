# EMSE patch validation extension

Use the original `patch-validation-reproduction-updated.zip` for the initial study, its OCI images, and the Click and Packaging repair artifacts. The extension archive supplies the additional case definitions, seeded test lists, logs, reports, and plot inputs. All measurements marked executed come from the recorded pytest invocations.

- `extension-urllib3/random.json` preserves each original observed random outcome and the additional executed outcomes. The confirmed counts in `analysis.json` require overlap with a failing node observed in the corresponding full mutated suite. The same-subset clean-base checks and the original receipts are included.
- `extension-urllib3/analysis.json` reports completed budget groups, trace-replay draws, the mixed-queue model, and Wilson intervals. The first ten replay draws at 50% and 75% also serve as the execution-check input. Only six-variant completed groups appear in the executed comparison. The additional runs contribute detection and node counts. Their wall times reflect concurrent work on the host.
- `extension-attrs/design.json` fixes the upstream commit, six edits, and seeds. `summary.json` contains full and changed-line selection results. `random.json` contains executed random outcomes. The coverage map was built on the clean base using per-test branch contexts.
- The mixed queue sums individually measured execution components from the same host. The early case uses a failing candidate's first observed failure and the full planned test run for a passing candidate. Process termination was excluded.
- `extension-urllib3/page-cache.json` records 40 cold/warm pairs and the verified Linux page residency for each query. The script changes the cache state of a private database copy inside the container.
- `pkg000-audit/coverage-pilot/summary.json` records the Packaging candidate and target results on the same selection. The artifact also retains the branch-context database built on the defective base.
- `extension-click/summary.json` records a clean-base persistent map build and four paired completion timings per mutant. Each pair shares the same eligible test pool, candidate, and container configuration. Run directories retain collection and call reports, commands, logs, and wall times.

Extract the original writing bundle under `patch-reproduction/clean-validation` so that its root is `patch-reproduction/clean-validation/writing-bundle`. Extract or copy it under `patch-reproduction/writing-bundle` for the attrs and Packaging replay scripts. Restore the study Docker images using the instructions shipped in the original archive. Clone `https://github.com/python-attrs/attrs.git` under `patch-reproduction/attrs-25.3.0` and check out `3dca08ce5bbe673d7df25f44f3dda92505d1043d`. The bundled wheels are available under `patch-reproduction/extension-wheels`.

From the repository root, use the recorded outputs to regenerate the summary and figures.

```powershell
python patch-reproduction/summarize_extension.py
python plot_patch_validation_figures.py writing-bundle.tar --extension patch-reproduction/extension-urllib3/analysis.json --screen-confirm patch-reproduction/extension-urllib3/screen-confirm-queue/summary.json --click-paired patch-reproduction/extension-click/summary.json --output emse-manuscript/figures
```

To rerun experiments, first move the existing results into a separate copy of the workspace for comparison. Keep the historical five-draw control or re-create it using the original study protocol.

```powershell
python patch-reproduction/extend_urllib3.py
python patch-reproduction/extend_urllib3.py --budget --budget-workers 6
python patch-reproduction/run_attrs_extension.py
python patch-reproduction/run_attrs_random.py
python patch-reproduction/run_fail_fast_queue.py
python patch-reproduction/run_fail_fast_queue.py --screen-confirm
python patch-reproduction/run_attrs_upstream.py
```

The fail-fast command executes four paired rounds of the same six-candidate mixed queue used for the timing reconstruction. It alternates the strategy executed first, uses pytest's `--maxfail=1`, and measures each queue through process exit. The coverage strategy uses the recorded persistent map. See `extension-urllib3/fail-fast-queue` for the protocol, queue wall times, and per-candidate reports. To repeat the experiment, move that results directory to a separate location first and keep the remaining inputs in place.

The `--screen-confirm` command runs four separate paired rounds against direct full-suite early stopping, alternating order. It starts a second container for the full suite only after a screening pass and measures the whole serial queue. The receipts are stored in `extension-urllib3/screen-confirm-queue`. Move that results directory aside to repeat this experiment.

The `--sensitivity` mode runs one matched pair at 1/6 passes and one at 5/6 passes. It preserves the original sequence of six source sites, switches which sites use comment-only passing controls, and reverses strategy order between the two pairs. Move `extension-urllib3/passing-sensitivity` aside before running `python patch-reproduction/run_fail_fast_queue.py --sensitivity`. The offline report separately enumerates six-candidate sums from the original four pairs, with replacement within passing and failing groups. The replay excludes whole-queue overhead and does not create new executions.

To repeat the matched Click study without overwriting the archived measurements, run `python patch-reproduction/run_click_paired.py --output patch-reproduction/click-paired-rerun`. The driver uses the original archived Click snapshot and two edits, builds a new persistent branch-coverage map, selects test contexts whose arcs touch the edited base line, and verifies collection order and failure identities for each pair. The charged lookup is one observed host-side source comparison and map query per variant.

To repeat the upstream multi-file Click case, run `python patch-reproduction/run_click_upstream.py --output patch-reproduction/upstream-click-rerun`. The pinned first parent and merged upstream tests and source files are archived under `extension-upstream-click/inputs`. The driver uses the same upstream test tree on both source versions, filters only pytest's `PytestRemovedIn10Warning` for compatibility with the older test definitions, builds a branch map on the defective base, selects the union across two edited production files, and validates the observed failures and test pools.

The upstream attrs case uses the pinned Packaging image, the attrs prerequisites above, and the base tar and source revisions under `extension-upstream-attrs/inputs`. Keep those inputs in place and move only that case's run directories aside to repeat it. The two tested revisions and the additional study-authored probe are recorded in `inputs/protocol.json` and the corresponding files.

For the Packaging coverage pilot, restore the base, candidate and target trees from the original Packaging reproduction archive. Run `python patch-reproduction/pkg000-audit/run_coverage_pilot.py`. With existing coverage and reports present, the driver verifies and reuses the recorded base map.

For the Linux page-cache comparison, mount the complete map directory at `/input` and the results directory at `/results`.

```powershell
$scripts = (Resolve-Path patch-reproduction).Path
$map = (Resolve-Path patch-reproduction/clean-validation/runs/map).Path
$results = (Resolve-Path patch-reproduction/extension-urllib3).Path
docker run --rm --network none --cpus 2 --memory 2g --cap-drop ALL --security-opt no-new-privileges `
  --mount "type=bind,source=$scripts\measure_cold_map.py,target=/bench.py,readonly" `
  --mount "type=bind,source=$map,target=/input,readonly" `
  --mount "type=bind,source=$results,target=/results" `
  --entrypoint python sha256:a54519eb9fb8f7a5a666d817b0e41a577c33b2ed9dd6889136555cd70ed194fc /bench.py
```

The original study run directories and their mounted reproduction paths are preserved as provenance. Paths in recorded command JSON refer to the original execution host.
