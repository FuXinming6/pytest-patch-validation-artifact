param(
    [Parameter(Mandatory)] [string] $Archive,
    [Parameter(Mandatory)] [string] $WorkDirectory,
    [string] $Python = "python",
    [string] $WordPython = $Python,
    [switch] $CompletedRun
)

$ErrorActionPreference = 'Stop'
$archivePath = (Resolve-Path -LiteralPath $Archive).Path
if ($CompletedRun) {
    $workPath = (Resolve-Path -LiteralPath $WorkDirectory).Path
} else {
    $workPath = (New-Item -ItemType Directory -Path $WorkDirectory).FullName
}
$bundle = Join-Path $workPath 'writing-bundle'
$runs = Join-Path $workPath 'runs'
if (-not $CompletedRun) {
    tar -xf $archivePath -C $workPath
    if ($LASTEXITCODE -ne 0) { throw "Archive extraction failed" }
}

$images = @(
    @('urllib3-optional-pilot.tar', 'agentdrift-urllib3-optional-pilot:local', 'sha256:50a111af8b964d94493614d81ea9cc5539a1490f305a81419e0d91be46acd425'),
    @('urllib3-coverage.tar', 'agentdrift-urllib3-coverage:local', 'sha256:a54519eb9fb8f7a5a666d817b0e41a577c33b2ed9dd6889136555cd70ed194fc')
)
foreach ($image in $images) {
    $file, $tag, $id = $image
    $local = docker image inspect $tag --format '{{.Id}}' 2>$null
    if ($local -ne $id) {
        docker load -i (Join-Path $bundle "REPRO/images/$file")
        if ($LASTEXITCODE -ne 0) { throw "Image import failed for $file" }
        $local = docker image inspect $tag --format '{{.Id}}'
    }
    if ($local -ne $id) { throw "Unexpected image ID for $tag" }
}

if (-not $CompletedRun) {
    & $Python (Join-Path $PSScriptRoot 'run_validation_study.py') $bundle $runs
    if ($LASTEXITCODE -ne 0) { throw "Validation study failed" }
}
& $Python (Join-Path $PSScriptRoot 'summarize_validation_study.py') $runs
if ($LASTEXITCODE -ne 0) { throw "Result validation failed" }
& $WordPython (Join-Path $PSScriptRoot '../emse-manuscript/build_manuscript.py') --validation-summary (Join-Path $runs 'summary.json') --output (Join-Path $workPath 'EMSE_Patch_Validation_Validated.docx')
if ($LASTEXITCODE -ne 0) { throw "Word manuscript generation failed" }
