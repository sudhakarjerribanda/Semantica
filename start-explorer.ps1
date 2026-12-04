# Starts the Semantica Explorer backend (API on :8000) using .env.local.
# Run the UI separately: cd semantica\explorer; npm.cmd run dev   -> http://localhost:5173
$root = $PSScriptRoot
Get-Content "$root\.env.local" | Where-Object { $_ -match '^\s*[^#\s][^=]*=' } | ForEach-Object {
    $k, $v = $_ -split '=', 2
    Set-Item "env:$($k.Trim())" $v.Trim()
}
$py = "$root\semantica\.venv\Scripts\python.exe"
$graph = Join-Path $root $env:EXPLORER_GRAPH
if (-not (Test-Path $graph)) { & $py "$root\make_sample_graph.py" $graph }
& "$root\semantica\.venv\Scripts\semantica-explorer.exe" --graph $graph --host $env:EXPLORER_HOST --port $env:EXPLORER_PORT --no-browser
