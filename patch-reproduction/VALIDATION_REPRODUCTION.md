# Batch and deadline experiment reproduction

Use Windows PowerShell, a running Docker Desktop Linux engine, and Python 3.12. The Word build additionally needs Python with python-docx. The entry point extracts the archive to a new directory, checks or imports the two pinned local image configurations, runs the experiment, checks and summarizes the outcomes, and writes the Word manuscript.

```powershell
& .\patch-reproduction\reproduce_validation.ps1 -Archive .\writing-bundle.tar -WorkDirectory .\patch-reproduction\new-validation -Python 'C:\path\to\python.exe' -WordPython 'C:\path\to\workspace\python.exe'
```

The Word step uses the manuscript, figures, and earlier supplementary results shipped in this workspace. The new fixed-deadline and batch tables are generated from the new trial data. The runner never needs the original computer's working directories or the previously generated coverage map. Its input is the archive plus the two pinned images.

The runs directory contains the new coverage database, generated per-variant test lists, the fixed protocol, Docker and pytest records, batch and deadline JSON, and a validated summary. A completed run can be summarized again without running containers.

```powershell
python .\patch-reproduction\summarize_validation_study.py .\patch-reproduction\new-validation\runs
```

To validate the image IDs and regenerate the Word manuscript from an existing completed run, add `-CompletedRun` and point `-WorkDirectory` at the directory that contains the existing `runs` folder.

The deadline starts at Docker invocation, excludes setup of prepared suite manifests, and timestamps the first unexpected call-phase failure observed by the host. The batch charges one persisted map and each measured selector lookup to the line-selection strategy. Its candidate-order sensitivity analysis permutes recorded costs and does not execute new runs.

The summary also includes estimates to the first observed failure for the uninstrumented full suite and line selection with either a fresh or an existing map. These estimates use the original uncapped batch traces and exclude the time to stop the container.

## Verify the Click auto003 case

After extracting the base writing bundle and importing the pinned coverage image, run the separate Click reproduction. It verifies the candidate hash, restores both commits, checks exact tree equality, and reruns the fail-to-pass and full-suite tests. The archive contains the original patch and Git bundle, a copy of the sampling record with machine-specific paths removed, the complete 17-node test list, and reference results from the local verification.

```powershell
& .\patch-reproduction\auto003-audit\reproduce_auto003.ps1 -BundleRoot .\patch-reproduction\new-validation\writing-bundle -WorkDirectory .\patch-reproduction\new-auto003 -Python 'C:\path\to\python.exe'
```

The manuscript and separate title-page draft in this package correspond to the archived results. Resolve author and availability placeholders before preparing the submission files.

## Verify the Packaging pkg000 case

The case inputs are in `patch-reproduction/pkg000-audit`. Import the Packaging image from the extracted writing bundle. Use `record.json` to check the SHA-256 of `candidate.diff` and to identify the exact base and target commits. Clone `pkg000.bundle` and create detached worktrees named `base`, `target`, and `candidate` beside `run_pkg000.py`. Check out the recorded base in the candidate worktree and apply `candidate.diff` with `git apply --index`. Its tree should differ from the recorded target.

Run `python run_pkg000.py --bundle-root <extracted-writing-bundle>` with the Docker engine available, then run `python compare_pkg000.py`. The latter reconciles fail-to-pass outcomes by exact pytest node ID. The archived summaries record expected counts. An unmatched prefix is kept separate from an exact match.
