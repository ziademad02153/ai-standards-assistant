# Reads one picture with the reader built into Windows (offline) and prints its lines: top, bottom, left, right (pixels) and text.
param([string]$Picture)
[Console]::OutputEncoding=[Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics,ContentType=WindowsRuntime]
$null=[Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]
$asTask=([System.WindowsRuntimeSystemExtensions].GetMethods()|Where-Object{$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'})[0]
function Wait-Op($op,$type){$task=$asTask.MakeGenericMethod($type).Invoke($null,@($op));$null=$task.Wait(-1);$task.Result}
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language 'en-US'))
if($null -eq $engine){exit 1}
$file=Wait-Op ([Windows.Storage.StorageFile]::GetFileFromPathAsync($Picture)) ([Windows.Storage.StorageFile])
$stream=Wait-Op ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder=Wait-Op ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap=Wait-Op ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
foreach($line in (Wait-Op ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])).Lines){
  $top=1e6;$end=0;$left=1e6;$right=0
  foreach($word in $line.Words){$box=$word.BoundingRect;$top=[Math]::Min($top,$box.Y);$end=[Math]::Max($end,$box.Y+$box.Height);$left=[Math]::Min($left,$box.X);$right=[Math]::Max($right,$box.X+$box.Width)}
  "$([int]$top)`t$([int]$end)`t$([int]$left)`t$([int]$right)`t$($line.Text)"
}
$stream.Dispose()
