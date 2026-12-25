# Installs this repository's pdf-a-markdown skill into the folders read by
# Codex, Antigravity, and OpenCode. By default it creates a Windows directory
# junction so all agents always read the exact same copy.
#
#   .\instalar.ps1              create any missing junctions
#   .\instalar.ps1 -Forzar      replace existing entry (saves .bak of a real directory)
#   .\instalar.ps1 -Copiar      copy instead of linking (if junctions are unavailable)
#   .\instalar.ps1 -Quitar      remove junctions created by this script (keeps real directories)
#
# Does not touch your notes or convert any files.

[CmdletBinding()]
param(
    [switch]$Forzar,
    [switch]$Copiar,
    [switch]$Quitar
)

$ErrorActionPreference = 'Stop'

$origen = Join-Path $PSScriptRoot 'pdf-a-markdown'
if (-not (Test-Path (Join-Path $origen 'SKILL.md'))) {
    throw "No encuentro la skill en $origen"
}

$destinos = @(
    (Join-Path $env:USERPROFILE '.agents\skills\pdf-a-markdown'),
    (Join-Path $env:USERPROFILE '.codex\skills\pdf-a-markdown'),
    (Join-Path $env:USERPROFILE '.config\opencode\skills\pdf-a-markdown')
)

function Get-Estado {
    param([string]$Ruta, [string]$Fuente)
    if (-not (Test-Path -LiteralPath $Ruta)) { return 'ausente' }
    $item = Get-Item -LiteralPath $Ruta -Force
    if ($item.LinkType -in @('Junction', 'SymbolicLink')) {
        $target = @($item.Target)[0]
        if ($target -and ([IO.Path]::GetFullPath($target).TrimEnd('\') -ieq [IO.Path]::GetFullPath($Fuente).TrimEnd('\'))) {
            return 'enlazada'
        }
        return 'junction-otro'
    }
    return 'directorio'
}

foreach ($destino in $destinos) {
    $estado = Get-Estado -Ruta $destino -Fuente $origen

    if ($Quitar) {
        switch ($estado) {
            'ausente' { Write-Host "  -   $destino (no existe)" }
            'enlazada' {
                # [IO.Directory]::Delete quita el enlace sin borrar el contenido enlazado.
                [IO.Directory]::Delete($destino, $false)
                Write-Host "  ok  $destino (enlace eliminado, la skill del repo sigue intacta)"
            }
            default { Write-Host "  !!  $destino no es un junction de esta skill; no lo toco" }
        }
        continue
    }

    if ($estado -eq 'enlazada') {
        Write-Host "  ok  $destino (ya enlazada)"
        continue
    }

    if ($estado -ne 'ausente') {
        if (-not $Forzar) {
            Write-Host "  !!  $destino ya existe como $estado; usa -Forzar para reemplazarlo"
            continue
        }
        if ($estado -eq 'directorio') {
            $bakRaiz = Join-Path $env:LOCALAPPDATA 'pdf2md\skills-bak'
            New-Item -ItemType Directory -Path $bakRaiz -Force | Out-Null
            $etiqueta = Split-Path -Leaf (Split-Path -Parent (Split-Path -Parent $destino))
            $bak = Join-Path $bakRaiz ("{0}-{1}-{2}" -f $etiqueta, (Split-Path -Leaf $destino), (Get-Date -Format 'yyyyMMdd-HHmmss'))
            Move-Item -LiteralPath $destino -Destination $bak
            Write-Host "  ok  copia de seguridad: $bak"
        } else {
            [IO.Directory]::Delete($destino, $false)
        }
    }

    $padre = Split-Path -Parent $destino
    if (-not (Test-Path -LiteralPath $padre)) {
        New-Item -ItemType Directory -Path $padre -Force | Out-Null
    }

    $copiarSkill = {
        param([string]$Src, [string]$Dst)
        if (-not (Test-Path -LiteralPath $Dst)) {
            New-Item -ItemType Directory -Path $Dst -Force | Out-Null
        }
        Get-ChildItem -LiteralPath $Src -Recurse -Force | Where-Object {
            $_.FullName -notmatch '[\\/]__pycache__([\\/]|$)' -and $_.Extension -ne '.pyc'
        } | ForEach-Object {
            $rel = $_.FullName.Substring($Src.Length).TrimStart('\', '/')
            $target = Join-Path $Dst $rel
            if ($_.PSIsContainer) {
                if (-not (Test-Path -LiteralPath $target)) {
                    New-Item -ItemType Directory -Path $target -Force | Out-Null
                }
            } else {
                $targetParent = Split-Path -Parent $target
                if (-not (Test-Path -LiteralPath $targetParent)) {
                    New-Item -ItemType Directory -Path $targetParent -Force | Out-Null
                }
                Copy-Item -LiteralPath $_.FullName -Destination $target -Force
            }
        }
    }

    if ($Copiar) {
        & $copiarSkill $origen $destino
        Write-Host "  ok  $destino (copia)"
    } else {
        cmd /c mklink /J "$destino" "$origen" | Out-Null
        if ($LASTEXITCODE -ne 0) {
            & $copiarSkill $origen $destino
            Write-Host "  ok  $destino (copia: no se pudo crear el junction)"
        } else {
            Write-Host "  ok  $destino (junction -> $origen)"
        }
    }
}

Write-Host ''
Write-Host 'Comprobacion de los scripts:'
$scripts = Get-ChildItem -LiteralPath (Join-Path $origen 'scripts') -Filter *.py
python -m py_compile @($scripts.FullName)
if ($LASTEXITCODE -eq 0) {
    Write-Host ("  ok  {0} scripts compilan" -f $scripts.Count)
} else {
    Write-Host '  !!  algun script no compila'
    exit 1
}
