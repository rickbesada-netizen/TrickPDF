# Runs real updates of the freshly built app against a local server that offers it as
# version 99: installed (button), installed (on close) and portable.
$ErrorActionPreference = "Stop"
$work = Join-Path $env:RUNNER_TEMP "update test"
New-Item -ItemType Directory -Force "$work\feed", "$work\portable" | Out-Null
Copy-Item dist\TrickPDF-Setup.exe, dist\TrickPDF.exe "$work\feed"
python packaging/make_manifest.py 99.0.0 1 "$work\feed\latest.json" "$work\feed\TrickPDF-Setup.exe" "$work\feed\TrickPDF.exe"
python -c "import pymupdf,sys; d=pymupdf.open(); d.new_page(); d.save(sys.argv[1])" "$work\my file.pdf"
$server = Start-Process python -ArgumentList "-m http.server 8765 --bind 127.0.0.1 --directory `"$work\feed`"" -PassThru -WindowStyle Hidden
$env:TRICKPDF_UPDATE_FEED = "http://127.0.0.1:8765/"
$env:TRICKPDF_UPDATE_TEST = "$work\log.txt"

function Wait-Until($what, [scriptblock]$test, $seconds = 180) {
    for ($i = 0; $i -lt $seconds; $i++) { if (& $test) { "  $what"; return }; Start-Sleep 1 }
    if (Test-Path $env:TRICKPDF_UPDATE_TEST) { Get-Content $env:TRICKPDF_UPDATE_TEST }
    Get-Process | Where-Object Name -like "*TrickPDF*" | Format-Table Id, Name, Path
    throw "timed out: $what"
}
function Hash($f) { try { (Get-FileHash $f -ErrorAction Stop).Hash } catch { "" } }
# Extra bytes at the end make the old exe differ from the new one, and it still runs.
function Mark($f) { $s = [IO.File]::Open($f, "Append"); $s.Write([byte[]](1..9), 0, 9); $s.Close() }
function Run-Update($name, $exe, $good, $relaunch) {
    "== $name"
    Remove-Item $env:TRICKPDF_UPDATE_TEST -ErrorAction SilentlyContinue
    Mark $exe
    if ((Hash $exe) -eq $good) { throw "could not mark the old exe" }
    Start-Process $exe -ArgumentList "`"$work\my file.pdf`""
    Wait-Until "exe replaced" { (Hash $exe) -eq $good }
    if ($relaunch) {
        Wait-Until "reopened with the same PDF" {
            (Get-Content $env:TRICKPDF_UPDATE_TEST -ErrorAction SilentlyContinue) -match "^updated .*my file\.pdf" }
    }
    Wait-Until "everything closed" { -not (Get-Process | Where-Object Name -like "*TrickPDF*") }
}

try {
    $app = "$work\installed app"
    $p = Start-Process dist\TrickPDF-Setup.exe -ArgumentList "/VERYSILENT /SUPPRESSMSGBOXES /CURRENTUSER /DIR=`"$app`"" -Wait -PassThru
    if ($p.ExitCode) { throw "install failed: $($p.ExitCode)" }
    $good = Hash dist\TrickPDF\TrickPDF.exe
    Run-Update "Installed, Restart and update" "$app\TrickPDF.exe" $good $true
    $env:TRICKPDF_UPDATE_ON_CLOSE = "1"
    Run-Update "Installed, on close" "$app\TrickPDF.exe" $good $false
    $env:TRICKPDF_UPDATE_ON_CLOSE = $null
    Copy-Item dist\TrickPDF.exe "$work\portable"
    Run-Update "Portable" "$work\portable\TrickPDF.exe" (Hash dist\TrickPDF.exe) $true
} finally {
    Stop-Process $server.Id -ErrorAction SilentlyContinue
}
