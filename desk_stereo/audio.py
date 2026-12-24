"""PulseAudio simple API, float32 streams with bounded server buffers."""
import ctypes as C
import ctypes.util
import numpy as np

class Spec(C.Structure):
    _fields_ = [('format', C.c_int), ('rate', C.c_uint32), ('channels', C.c_uint8)]

class Buffer(C.Structure):
    _fields_ = [(name, C.c_uint32) for name in ('maxlength', 'tlength', 'prebuf', 'minreq', 'fragsize')]

class Stream:
    def __init__(self, device, record=False, rate=48000, channels=2, app_name="Desk Stereo"):
        self.channels = channels
        self.lib = C.CDLL(ctypes.util.find_library('pulse-simple'))
        self.lib.pa_simple_new.restype = C.c_void_p
        self.lib.pa_simple_new.argtypes = [C.c_char_p,C.c_char_p,C.c_int,C.c_char_p,C.c_char_p,C.POINTER(Spec),C.c_void_p,C.POINTER(Buffer),C.POINTER(C.c_int)]
        for name in ('read', 'write'):
            fn = getattr(self.lib, 'pa_simple_'+name)
            fn.argtypes = [C.c_void_p,C.c_void_p,C.c_size_t,C.POINTER(C.c_int)]
        self.lib.pa_simple_free.argtypes = [C.c_void_p]
        error = C.c_int()
        spec = Spec(5, rate, channels)  # PA_SAMPLE_FLOAT32LE
        block = rate // 100 * channels * 4
        attr = Buffer(block*20, block*4, block*2, block, block)
        self.handle = self.lib.pa_simple_new(None,app_name.encode(),2 if record else 1,device.encode(),b'Desk Stereo internal',C.byref(spec),None,C.byref(attr),C.byref(error))
        if not self.handle:
            raise RuntimeError(f'Could not open audio stream ({device}), PulseAudio error {error.value}')

    def read(self, frames):
        samples = np.empty((frames,self.channels),dtype='<f4')
        self._io('read',samples)
        return samples

    def write(self, samples):
        self._io('write',np.ascontiguousarray(samples,dtype='<f4'))

    def _io(self, method, samples):
        error = C.c_int()
        if getattr(self.lib,'pa_simple_'+method)(self.handle,samples.ctypes.data,samples.nbytes,C.byref(error)) < 0:
            raise RuntimeError(f'Audio transfer failed, PulseAudio error {error.value}')

    def close(self):
        if self.handle:
            self.lib.pa_simple_free(self.handle)
            self.handle = None
