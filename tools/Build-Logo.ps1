$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing

$taskRoot = Split-Path -Parent $PSScriptRoot
$taskAssetDir = Join-Path $taskRoot 'assets'
$taskSource = [System.Drawing.Bitmap]::FromFile((Join-Path $taskAssetDir 'branding\reverse-link-v1.png'))

function New-LogoBitmap([int]$Size) {
    $taskBitmap = New-Object System.Drawing.Bitmap($Size, $Size)
    return ,$taskBitmap
}

function New-LogoGraphics($Bitmap) {
    $taskGraphics = [System.Drawing.Graphics]::FromImage($Bitmap)
    $taskGraphics.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $taskGraphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $taskGraphics.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
    $taskGraphics.CompositingQuality = [System.Drawing.Drawing2D.CompositingQuality]::HighQuality
    return $taskGraphics
}

try {
    # Remove the generator's generous canvas margins without changing the mark.
    $taskMinX, $taskMinY = $taskSource.Width, $taskSource.Height
    $taskMaxX, $taskMaxY = 0, 0
    for ($taskY = 0; $taskY -lt $taskSource.Height; $taskY++) {
        for ($taskX = 0; $taskX -lt $taskSource.Width; $taskX++) {
            if ($taskSource.GetPixel($taskX, $taskY).A -gt 16) {
                $taskMinX = [Math]::Min($taskMinX, $taskX)
                $taskMinY = [Math]::Min($taskMinY, $taskY)
                $taskMaxX = [Math]::Max($taskMaxX, $taskX)
                $taskMaxY = [Math]::Max($taskMaxY, $taskY)
            }
        }
    }
    if ($taskMaxX -le $taskMinX) { throw 'The source logo is empty.' }
    $taskBounds = New-Object System.Drawing.Rectangle($taskMinX, $taskMinY, ($taskMaxX - $taskMinX + 1), ($taskMaxY - $taskMinY + 1))
    $taskMark = New-LogoBitmap 1024
    $taskGraphics = New-LogoGraphics $taskMark
    try {
        $taskWidth = 992
        $taskHeight = $taskWidth * $taskBounds.Height / $taskBounds.Width
        $taskTarget = New-Object System.Drawing.RectangleF(((1024 - $taskWidth) / 2), ((1024 - $taskHeight) / 2), $taskWidth, $taskHeight)
        $taskGraphics.DrawImage($taskSource, $taskTarget, $taskBounds, [System.Drawing.GraphicsUnit]::Pixel)
    } finally { $taskGraphics.Dispose() }
    $taskMark.Save((Join-Path $taskAssetDir 'bridge-mark.png'), [System.Drawing.Imaging.ImageFormat]::Png)

    $taskMark.Save((Join-Path $taskAssetDir 'branding\reverse-link-app.png'), [System.Drawing.Imaging.ImageFormat]::Png)

    # Store real, separately rasterized frames for Windows and high-DPI displays.
    $taskSizes = @(16, 20, 24, 32, 40, 48, 64, 128, 256)
    $taskFrames = @()
    foreach ($taskSize in $taskSizes) {
        $taskFrame = New-LogoBitmap $taskSize
        $taskGraphics = New-LogoGraphics $taskFrame
        $taskMemory = New-Object System.IO.MemoryStream
        try {
            $taskGraphics.DrawImage($taskMark, 0, 0, $taskSize, $taskSize)
            $taskFrame.Save($taskMemory, [System.Drawing.Imaging.ImageFormat]::Png)
            $taskFrames += ,$taskMemory.ToArray()
        } finally { $taskMemory.Dispose(); $taskGraphics.Dispose(); $taskFrame.Dispose() }
    }
    $taskStream = [System.IO.File]::Create((Join-Path $taskAssetDir 'bridge.ico'))
    $taskWriter = New-Object System.IO.BinaryWriter($taskStream)
    try {
        $taskWriter.Write([uint16]0); $taskWriter.Write([uint16]1); $taskWriter.Write([uint16]$taskSizes.Count)
        $taskOffset = 6 + 16 * $taskSizes.Count
        for ($taskIndex = 0; $taskIndex -lt $taskSizes.Count; $taskIndex++) {
            $taskDimension = if ($taskSizes[$taskIndex] -eq 256) { 0 } else { $taskSizes[$taskIndex] }
            $taskWriter.Write([byte]$taskDimension); $taskWriter.Write([byte]$taskDimension)
            $taskWriter.Write([byte]0); $taskWriter.Write([byte]0)
            $taskWriter.Write([uint16]1); $taskWriter.Write([uint16]32)
            $taskWriter.Write([uint32]$taskFrames[$taskIndex].Length); $taskWriter.Write([uint32]$taskOffset)
            $taskOffset += $taskFrames[$taskIndex].Length
        }
        foreach ($taskFrameBytes in $taskFrames) { $taskWriter.Write([byte[]]$taskFrameBytes) }
    } finally { $taskWriter.Dispose() }
    Write-Output 'Built application ICO (16-256 px), transparent title-bar mark and app preview.'
} finally {
    $taskSource.Dispose()
    if ($taskMark) { $taskMark.Dispose() }
}
