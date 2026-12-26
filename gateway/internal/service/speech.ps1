$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Speech
$inputData = [Console]::In.ReadToEnd() | ConvertFrom-Json
$language = [Globalization.CultureInfo]::GetCultureInfo($inputData.language)
$stream = [IO.MemoryStream]::new()
if ($inputData.text) {
    $engine = [System.Speech.Synthesis.SpeechSynthesizer]::new()
    try {
        $voice = $engine.GetInstalledVoices($language) | Where-Object Enabled | Select-Object -First 1
        if (-not $voice) { throw 'language unavailable' }
        $engine.SelectVoice($voice.VoiceInfo.Name)
        $engine.Rate = [int]$inputData.rate
        $engine.SetOutputToWaveStream($stream)
        $engine.Speak([string]$inputData.text)
        $engine.SetOutputToNull()
        $out = @{wav=[Convert]::ToBase64String($stream.ToArray())}
    } finally { $engine.Dispose() }
} else {
    $engine = [System.Speech.Recognition.SpeechRecognitionEngine]::new($language)
    try {
        $engine.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
        $raw = [Convert]::FromBase64String($inputData.wav)
        $stream.Write($raw,0,$raw.Length)
        $stream.Position = 0
        $engine.SetInputToWaveStream($stream)
        $parts = @()
        while ($true) {
            try { $result = $engine.Recognize() }
            catch [System.InvalidOperationException] {
                if ($parts.Count -gt 0 -and $stream.Position -eq $stream.Length) { break }
                throw
            }
            if ($null -eq $result) { break }
            $parts += @{text=$result.Text;confidence=$result.Confidence;duration_ms=[int]$result.Audio.Duration.TotalMilliseconds}
        }
        $out = @{segments=$parts}
    } finally { $engine.Dispose() }
}
$stream.Dispose()
[Console]::Write(($out | ConvertTo-Json -Depth 4 -Compress))
