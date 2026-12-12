# Convert the approved artwork to desktop/browser icon containers without redrawing it.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$assetRoot = Join-Path $PSScriptRoot 'assets'
$approved = Join-Path $assetRoot 'zheron/finals-v1/zheron-icon-04-jade.png'
$source = [System.Drawing.Bitmap]::FromFile($approved)
function Get-IconPng([int]$size) {
  $bitmap = New-Object System.Drawing.Bitmap($size, $size, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
  $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
  $graphics.Clear([System.Drawing.Color]::Transparent)
  $graphics.CompositingMode = [System.Drawing.Drawing2D.CompositingMode]::SourceCopy
  $graphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
  $graphics.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
  $graphics.DrawImage($source, 0, 0, $size, $size)
  $stream = New-Object System.IO.MemoryStream
  $bitmap.Save($stream, [System.Drawing.Imaging.ImageFormat]::Png)
  $bytes = $stream.ToArray()
  $stream.Dispose(); $graphics.Dispose(); $bitmap.Dispose()
  return ,$bytes
}
try {
  [System.IO.File]::WriteAllBytes((Join-Path $assetRoot 'zheron.png'), (Get-IconPng 1024))
  $ico = New-Object System.IO.MemoryStream
  $writer = New-Object System.IO.BinaryWriter($ico)
  $sizes = @(16, 32, 48, 64, 128, 256)
  $frames = @($sizes | ForEach-Object { ,(Get-IconPng $_) })
  $writer.Write([uint16]0); $writer.Write([uint16]1); $writer.Write([uint16]$sizes.Count)
  $offset = 6 + 16 * $sizes.Count
  for ($i=0; $i -lt $sizes.Count; $i++) {
    $dimension = if ($sizes[$i] -eq 256) { 0 } else { $sizes[$i] }
    $writer.Write([byte]$dimension); $writer.Write([byte]$dimension)
    $writer.Write([byte]0); $writer.Write([byte]0)
    $writer.Write([uint16]1); $writer.Write([uint16]32)
    $writer.Write([uint32]$frames[$i].Length); $writer.Write([uint32]$offset)
    $offset += $frames[$i].Length
  }
  foreach ($frame in $frames) { $writer.Write([byte[]]$frame) }
  [System.IO.File]::WriteAllBytes((Join-Path $assetRoot 'zheron.ico'), $ico.ToArray())
  $writer.Dispose(); $ico.Dispose()
  $icns = New-Object System.IO.MemoryStream
  $chunks = @(@('ic07',128), @('ic08',256), @('ic09',512), @('ic10',1024))
  function Write-BigEndian($stream, [int]$value) {
    $bytes = [System.BitConverter]::GetBytes($value)
    [Array]::Reverse($bytes); $stream.Write($bytes,0,4)
  }
  foreach ($chunk in $chunks) {
    $bytes = Get-IconPng $chunk[1]
    $type = [System.Text.Encoding]::ASCII.GetBytes($chunk[0])
    $icns.Write($type,0,4); Write-BigEndian $icns ($bytes.Length + 8)
    $icns.Write($bytes,0,$bytes.Length)
  }
  $container = New-Object System.IO.MemoryStream
  $magic = [System.Text.Encoding]::ASCII.GetBytes('icns')
  $container.Write($magic,0,4); Write-BigEndian $container ($icns.Length + 8)
  $payload = $icns.ToArray(); $container.Write($payload,0,$payload.Length)
  [System.IO.File]::WriteAllBytes((Join-Path $assetRoot 'zheron.icns'), $container.ToArray())
  $container.Dispose(); $icns.Dispose()
  $publicRoot = Join-Path $PSScriptRoot '../frontend-enterprise/public'
  [System.IO.File]::WriteAllBytes((Join-Path $publicRoot 'favicon.png'), (Get-IconPng 64))
  Copy-Item -LiteralPath (Join-Path $assetRoot 'zheron.ico') -Destination (Join-Path $publicRoot 'favicon.ico') -Force
  [System.IO.File]::WriteAllBytes((Join-Path $publicRoot 'zheron-icon.png'), (Get-IconPng 192))
  # Older web manifests may still request this address; serve the new artwork.
  Copy-Item -LiteralPath (Join-Path $publicRoot 'zheron-icon.png') -Destination (Join-Path $publicRoot 'staffdeck-icon.png') -Force
  Write-Output 'Prepared ZHERON PNG, ICO, ICNS and browser icons from approved concept 04.'
} finally { $source.Dispose() }
