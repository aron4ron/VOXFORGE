// appcap.exe - VOXFORGE application audio capture helper.
//
// Captures ONLY the audio rendered by one process tree using the
// Windows WASAPI process loopback (the same mechanism OBS/Discord
// use for per-app audio), and writes raw PCM to stdout.
//
// Usage: appcap.exe <pid>
//   stdout: PCM 16-bit / 48000 Hz / stereo interleaved (binary)
//   stderr: APPCAP_FORMAT rate=48000 ch=2 bits=16
//           APPCAP_READY
//           APPCAP_END            (target exited or stdin closed)
//           APPCAP_ERROR <stage> 0x........ (fatal)
// Exit: 0 = normal end, 1 = error.
// Ends when the target process exits or stdin reaches EOF.
//
// MinGW does not ship audioclientactivationparams.h, so the two
// activation interfaces and the activation-params struct are
// defined here (layouts match the Windows SDK).
#include <windows.h>
#include <audioclient.h>
#include <mmdeviceapi.h>
#include <propvarutil.h>
#include <stdio.h>
#include <atomic>

// ---- self-defined activation types (Windows SDK layouts) ----
enum ACT_TYPE { ACT_DEFAULT = 0, ACT_PROCESS_LOOPBACK = 1 };
enum PL_MODE { PL_INCLUDE_TREE = 0, PL_EXCLUDE_TREE = 1 };
struct PL_PARAMS {
    DWORD TargetProcessId;
    PL_MODE ProcessLoopbackMode;
};
struct ACTIVATION_PARAMS {
    ACT_TYPE ActivationType;
    union {
        PL_PARAMS ProcessLoopbackParams;
    };
};

static const GUID IID_IAudioClient_ =
    {0x1cb9ad4c, 0xdbfa, 0x4c32,
     {0xb1, 0x78, 0xc2, 0xf5, 0x68, 0xa7, 0x03, 0xb2}};
static const GUID IID_IAudioCaptureClient_ =
    {0xc8adbd64, 0xe71e, 0x48a0,
     {0xa4, 0xde, 0x18, 0x5c, 0x39, 0x5c, 0xd3, 0x17}};
static const GUID IID_ICompletionHandler =
    {0x41d949ab, 0x9862, 0x444a,
     {0x80, 0xf6, 0xc2, 0x61, 0x33, 0x4d, 0xa5, 0xeb}};
static const GUID IID_IAsyncOperation =
    {0x72a79923, 0x262e, 0x4fab,
     {0xbc, 0x7b, 0xf6, 0x6c, 0xdb, 0x10, 0x79, 0xc6}};
static const GUID IID_IAgileObject_ =
    {0x94ea2b94, 0xe9cc, 0x49e0,
     {0xc0, 0xff, 0xee, 0x64, 0xca, 0x8f, 0x5b, 0x90}};

struct IAsyncOperation : public IUnknown {
    virtual HRESULT STDMETHODCALLTYPE GetActivateResult(
        HRESULT* activateResult, IUnknown** activatedInterface) = 0;
};
struct ICompletionHandler : public IUnknown {
    virtual HRESULT STDMETHODCALLTYPE ActivateCompleted(
        IAsyncOperation* operation) = 0;
};

typedef HRESULT (WINAPI *ActivateFn)(LPCWSTR, REFIID, PROPVARIANT*,
                                     ICompletionHandler*,
                                     IAsyncOperation**);

static std::atomic<bool> g_stop{false};

class Handler : public ICompletionHandler {
public:
    std::atomic<long> ref{1};
    HANDLE done = nullptr;
    HRESULT result = E_FAIL;
    IAudioClient* client = nullptr;

    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID riid,
                                             void** ppv) override {
        if (!ppv) return E_POINTER;
        if (riid == IID_IUnknown || riid == IID_ICompletionHandler) {
            *ppv = static_cast<ICompletionHandler*>(this);
        } else if (riid == IID_IAgileObject_) {
            *ppv = this;
        } else {
            *ppv = nullptr;
            return E_NOINTERFACE;
        }
        AddRef();
        return S_OK;
    }
    ULONG STDMETHODCALLTYPE AddRef() override {
        return (ULONG)++ref;
    }
    ULONG STDMETHODCALLTYPE Release() override {
        long r = --ref;
        if (r == 0) delete this;
        return (ULONG)r;
    }
    HRESULT STDMETHODCALLTYPE ActivateCompleted(
        IAsyncOperation* operation) override {
        HRESULT hrAct = E_FAIL;
        IUnknown* unk = nullptr;
        HRESULT hr = operation->GetActivateResult(&hrAct, &unk);
        if (SUCCEEDED(hr) && SUCCEEDED(hrAct) && unk) {
            hr = unk->QueryInterface(IID_IAudioClient_,
                                     (void**)&client);
            unk->Release();
        } else if (FAILED(hr)) {
            hrAct = hr;
        }
        result = hrAct;
        if (done) SetEvent(done);
        return S_OK;
    }
};

static DWORD WINAPI stdin_watch(LPVOID) {
    char buf[64];
    DWORD n = 0;
    HANDLE h = GetStdHandle(STD_INPUT_HANDLE);
    // Returns on any input, EOF or error -> stop.
    ReadFile(h, buf, sizeof(buf), &n, nullptr);
    g_stop = true;
    return 0;
}

static void err(const char* stage, HRESULT hr) {
    fprintf(stderr, "APPCAP_ERROR %s 0x%08lx\n", stage,
            (unsigned long)hr);
    fflush(stderr);
}

int main(int argc, char** argv) {
    if (argc < 2) {
        fprintf(stderr, "usage: appcap.exe <pid>\n");
        return 1;
    }
    DWORD pid = (DWORD)strtoul(argv[1], nullptr, 10);
    if (pid == 0) {
        fprintf(stderr, "APPCAP_ERROR bad_pid\n");
        return 1;
    }
    HANDLE hProc = OpenProcess(SYNCHRONIZE, FALSE, pid);
    if (!hProc) {
        err("open_process", HRESULT_FROM_WIN32(GetLastError()));
        return 1;
    }
    HRESULT hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    if (FAILED(hr)) {
        err("co_init", hr);
        return 1;
    }
    HMODULE mm = LoadLibraryW(L"mmdevapi.dll");
    auto activate = mm ? (ActivateFn)GetProcAddress(
        mm, "ActivateAudioInterfaceAsync") : nullptr;
    if (!activate) {
        err("no_activate_fn", E_NOTIMPL);
        return 1;
    }

    Handler* handler = new Handler();
    handler->done = CreateEvent(nullptr, TRUE, FALSE, nullptr);
    ACTIVATION_PARAMS params{};
    params.ActivationType = ACT_PROCESS_LOOPBACK;
    params.ProcessLoopbackParams.TargetProcessId = pid;
    params.ProcessLoopbackParams.ProcessLoopbackMode =
        PL_INCLUDE_TREE;
    PROPVARIANT pv{};
    pv.vt = VT_BLOB;
    pv.blob.cbSize = sizeof(params);
    pv.blob.pBlobData = (BYTE*)&params;
    IAsyncOperation* op = nullptr;
    hr = activate(L"VAD\\Process_Loopback", IID_IAudioClient_, &pv,
                  handler, &op);
    if (FAILED(hr)) {
        err("activate_call", hr);
        return 1;
    }
    if (WaitForSingleObject(handler->done, 15000) != WAIT_OBJECT_0
        || FAILED(handler->result) || !handler->client) {
        err("activate_result", handler->result);
        return 1;
    }
    if (op) op->Release();
    IAudioClient* client = handler->client;

    WAVEFORMATEX fmt{};
    fmt.wFormatTag = WAVE_FORMAT_PCM;
    fmt.nChannels = 2;
    fmt.nSamplesPerSec = 48000;
    fmt.wBitsPerSample = 16;
    fmt.nBlockAlign = fmt.nChannels * fmt.wBitsPerSample / 8;
    fmt.nAvgBytesPerSec = fmt.nSamplesPerSec * fmt.nBlockAlign;
    hr = client->Initialize(
        AUDCLNT_SHAREMODE_SHARED,
        AUDCLNT_STREAMFLAGS_LOOPBACK
            | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM,
        0, 0, &fmt, nullptr);
    if (FAILED(hr)) {
        err("initialize", hr);
        return 1;
    }
    IAudioCaptureClient* cap = nullptr;
    hr = client->GetService(IID_IAudioCaptureClient_, (void**)&cap);
    if (FAILED(hr)) {
        err("get_service", hr);
        return 1;
    }
    hr = client->Start();
    if (FAILED(hr)) {
        err("start", hr);
        return 1;
    }
    fprintf(stderr, "APPCAP_FORMAT rate=48000 ch=2 bits=16\n");
    fprintf(stderr, "APPCAP_READY\n");
    fflush(stderr);

    HANDLE hOut = GetStdHandle(STD_OUTPUT_HANDLE);
    CreateThread(nullptr, 0, stdin_watch, nullptr, 0, nullptr);
    while (!g_stop) {
        if (WaitForSingleObject(hProc, 0) == WAIT_OBJECT_0) break;
        UINT32 packet = 0;
        hr = cap->GetNextPacketSize(&packet);
        if (FAILED(hr)) {
            err("packet_size", hr);
            client->Stop();
            return 1;
        }
        bool any = false;
        while (packet > 0) {
            BYTE* data = nullptr;
            UINT32 frames = 0;
            DWORD flags = 0;
            hr = cap->GetBuffer(&data, &frames, &flags, nullptr,
                                nullptr);
            if (FAILED(hr)) {
                err("get_buffer", hr);
                client->Stop();
                return 1;
            }
            if (frames > 0) {
                DWORD bytes = frames * fmt.nBlockAlign;
                if (flags & AUDCLNT_BUFFERFLAGS_SILENT) {
                    static const BYTE zeros[65536] = {0};
                    DWORD left = bytes;
                    while (left > 0 && !g_stop) {
                        DWORD chunk = left > sizeof(zeros)
                            ? sizeof(zeros) : left;
                        DWORD written = 0;
                        if (!WriteFile(hOut, zeros, chunk,
                                       &written, nullptr)) {
                            g_stop = true;  // parent went away
                        }
                        left -= chunk;
                    }
                } else {
                    DWORD written = 0;
                    if (!WriteFile(hOut, data, bytes, &written,
                                   nullptr)) {
                        g_stop = true;  // parent went away
                    }
                }
            }
            cap->ReleaseBuffer(frames);
            any = true;
            hr = cap->GetNextPacketSize(&packet);
            if (FAILED(hr)) {
                err("packet_size", hr);
                client->Stop();
                return 1;
            }
        }
        if (!any) Sleep(3);
    }
    client->Stop();
    fprintf(stderr, "APPCAP_END\n");
    fflush(stderr);
    return 0;
}
