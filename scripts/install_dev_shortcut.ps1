# Creates the "LayerForge (dev)" shortcut on the Desktop and in the Start menu (run once).
# It starts scripts\layerforge_dev.pyw with the project venv's pythonw.exe: the normal LayerForge
# window, run from source, with a Restart button.  The packaged LayerForge.exe is not affected.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
$script = Join-Path $root "scripts\layerforge_dev.pyw"
if (-not (Test-Path $pythonw)) { throw "Project venv not found: $pythonw" }
$shell = New-Object -ComObject WScript.Shell
foreach ($folder in @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"))) {
    $link = $shell.CreateShortcut((Join-Path $folder "LayerForge (dev).lnk"))
    $link.TargetPath = $pythonw
    $link.Arguments = "`"$script`""
    $link.WorkingDirectory = $root
    $link.Description = "LayerForge development mode (runs from source)"
    $link.IconLocation = (Join-Path $root "packaging\LayerForge.ico") + ",0"
    $link.Save()
    Write-Host "Created $($link.FullName)"
}
