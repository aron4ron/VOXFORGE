# VOXFORGE: torchaudio.save fallback to soundfile (see setup_engines.ps1).
try:
    import torchaudio as _ta
    _orig_save = _ta.save
    def _save_with_fallback(uri, src, sample_rate, *args, **kwargs):
        try:
            return _orig_save(uri, src, sample_rate, *args, **kwargs)
        except Exception:
            import soundfile as _sf
            data = src.detach().cpu().numpy()
            if data.ndim == 2:
                data = data.T
            _sf.write(str(uri), data, sample_rate)
    _ta.save = _save_with_fallback
except Exception:
    pass
