param([ValidateSet('auto','zh','en')][string]$Language='auto')
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.DataWriter,Windows.Foundation,ContentType=WindowsRuntime]

$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() |
    Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and
        $_.GetGenericArguments().Length -eq 1 -and $_.GetParameters().Length -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation' + [char]96 + '1' } |
    Select-Object -First 1
if (-not $asTask) { throw 'Windows OCR async bridge is unavailable.' }
$available = @([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages)
$tags = ($available | ForEach-Object { $_.LanguageTag }) -join ','
$engine = $null
if ($Language -eq 'auto') {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
} else {
    $match = $available | Where-Object { $_.LanguageTag -like "$Language-*" } |
        Sort-Object { if ($_.LanguageTag -match 'Hans|CN|en-US') { 0 } else { 1 } } | Select-Object -First 1
    if ($match) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($match) }
}
if (-not $engine) { [Console]::WriteLine("UNAVAILABLE|$tags"); exit 0 }
[Console]::WriteLine("READY|$($engine.RecognizerLanguage.LanguageTag)|$tags")

function Wait-Operation($operation, $type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
    $task.GetAwaiter().GetResult()
}

while ($null -ne ($line = [Console]::ReadLine())) {
    if ($line -eq 'STOP') { break }
    $stream = $null
    $writer = $null
    $bitmap = $null
    try {
        $bytes = [Convert]::FromBase64String($line)
        $stream = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
        $writer = New-Object Windows.Storage.Streams.DataWriter($stream)
        $writer.WriteBytes($bytes)
        $null = Wait-Operation ($writer.StoreAsync()) ([uint32])
        $null = $writer.DetachStream()
        $stream.Seek(0)
        $decoder = Wait-Operation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Wait-Operation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result = Wait-Operation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        [Console]::WriteLine('OK ' + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($result.Text)))
    } catch {
        [Console]::WriteLine('ERROR')
    } finally {
        if ($bitmap) { $bitmap.Dispose() }
        if ($writer) { $writer.Dispose() }
        if ($stream) { $stream.Dispose() }
    }
}

