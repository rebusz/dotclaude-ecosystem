<#
  git_hygiene_scheduled.ps1 - daily SAFE (dry-run) git-hygiene report.

  Registered as Windows Scheduled Task "TsignalGitHygiene". This wrapper NEVER
  reaps - it runs git_hygiene.py in dry-run only and records the report. Actual
  cleanup stays a deliberate manual step:
      py "$env:USERPROFILE\.claude\scripts\git_hygiene.py" --repo "<repo>" --apply

  Surfaces, per run: reapable branch/worktree inventory + a primary-off-main /
  unpushed-R3 drift ALARM.

  Output:
    ~\.claude\state\git_hygiene\report-latest_<repo>.txt   (overwritten each run)
    ~\.claude\state\git_hygiene\summary.log                (one appended line/run)

  Rollback (remove the automation entirely):
      schtasks /Delete /TN TsignalGitHygiene /F
#>
param(
    [string]   $Script   = (Join-Path $env:USERPROFILE '.claude\scripts\git_hygiene.py'),
    [string]   $StateDir = (Join-Path $env:USERPROFILE '.claude\state\git_hygiene'),
    # Repos this automaton watches. Add more paths here as the ecosystem grows.
    [string[]] $Repos    = @('D:\APPS\Tsignal 5.0', 'D:\dotclaude\dotclaude-ecosystem'),
    # Per-repo budget. Repos x budget must stay under the task's 15 min limit: a run
    # killed by Task Scheduler cannot report its own failure.
    [int]      $RepoTimeoutSeconds = 390
)
$ErrorActionPreference = 'SilentlyContinue'
# Never block on a credential prompt under Task Scheduler (no console) - any git
# op that would prompt fails fast instead of hanging the task (-> 0xC000013A).
$env:GIT_TERMINAL_PROMPT = '0'
# Read-only report: never take index.lock in a worktree another session is using.
$env:GIT_OPTIONAL_LOCKS = '0'
$env:PYTHONIOENCODING = 'utf-8'
$ideaDigest = Join-Path $env:USERPROFILE '.claude\scripts\idea_digest.py'
$workflowTriggerFile = 'D:\dotclaude\dotclaude-ecosystem\design\workflow_os_revisit_triggers.json'
New-Item -ItemType Directory -Force -Path $stateDir | Out-Null

# Run the report with a time budget. Returns its text plus '' or the reason it is not usable.
function Invoke-Report([string] $Repo) {
    $out = [IO.Path]::GetTempFileName()
    $err = [IO.Path]::GetTempFileName()
    try {
        $proc = Start-Process py -ArgumentList ('"{0}" --repo "{1}"' -f $Script, $Repo) -PassThru `
                              -NoNewWindow -RedirectStandardOutput $out -RedirectStandardError $err
        if ($null -eq $proc) { return @{ Text = ''; Failure = 'could not start py' } }
        $null = $proc.Handle   # without a cached handle ExitCode stays empty in Windows PowerShell
        $failure = ''
        if (-not $proc.WaitForExit($RepoTimeoutSeconds * 1000)) {
            & taskkill.exe /PID $proc.Id /T /F 2>&1 | Out-Null   # py launcher + python + git
            $failure = "timed out after $RepoTimeoutSeconds s"
        }
        elseif ($proc.ExitCode -ne 0) { $failure = "exit code $($proc.ExitCode)" }
        $text = (Get-Content -LiteralPath $out -Raw -Encoding UTF8) + (Get-Content -LiteralPath $err -Raw -Encoding UTF8)
        if (-not $failure -and $text -notmatch '(?m)^TOTALS:') { $failure = 'report has no TOTALS line' }
        return @{ Text = $text; Failure = $failure }
    }
    finally { Remove-Item -LiteralPath $out, $err -Force }
}

foreach ($repo in $repos) {
    if (-not (Test-Path $repo)) { continue }
    $tag    = ($repo -replace '[:\\ ]', '_')
    # NOTE: no --fetch here. A scheduled, console-less `git fetch` over https can
    # hang/credential-prompt and kill the task; local origin/* refs are refreshed
    # by normal interactive pulls and are fresh enough for a daily nudge. Run the
    # manual reaper with --fetch when you want network-current data.
    $run    = Invoke-Report $repo
    $report = $run.Text
    # A run that produced no usable report is an ALARM, never "ok" (2026-12-26: the task
    # hit its time limit and logged two empty reports as [ok]).
    if ($run.Failure) { $report = "  ! REPORT FAILED: $($run.Failure)`r`n" + $report }

    Set-Content -Path (Join-Path $stateDir ("report-latest_{0}.txt" -f $tag)) `
                -Value $report -Encoding UTF8

    $totalsLine = ($report -split "`n" | Select-String -Pattern 'TOTALS:' | Select-Object -First 1)
    $totals = if ($totalsLine) { $totalsLine.ToString().Trim() } else { 'TOTALS: (none)' }
    if ($run.Failure) { $totals = "REPORT FAILED: $($run.Failure)" }
    $alarm  = if ($report -match '(?m)^\s*!\s') { 'ALARM' } else { 'ok' }
    $stamp  = Get-Date -Format 'yyyy-MM-dd HH:mm'

    Add-Content -Path (Join-Path $stateDir 'summary.log') `
                -Value ("{0} [{1}] {2} :: {3}" -f $stamp, $alarm, $repo, $totals) `
                -Encoding UTF8
}

if ((Test-Path $ideaDigest) -and (Test-Path $workflowTriggerFile)) {
    $triggerReport = & py $ideaDigest workflow-triggers --file $workflowTriggerFile 2>&1 | Out-String
    Set-Content -Path (Join-Path $stateDir 'workflow-os-triggers-latest.txt') `
                -Value $triggerReport -Encoding UTF8

    $triggerTotalsLine = ($triggerReport -split "`n" | Select-String -Pattern '^TOTALS:' | Select-Object -First 1)
    $triggerTotals = if ($triggerTotalsLine) { $triggerTotalsLine.ToString().Trim() } else { 'TOTALS: (none)' }
    $stamp = Get-Date -Format 'yyyy-MM-dd HH:mm'
    Add-Content -Path (Join-Path $stateDir 'summary.log') `
                -Value ("{0} [workflow-os] triggers :: {1}" -f $stamp, $triggerTotals) `
                -Encoding UTF8
}
