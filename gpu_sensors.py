"""Windows WDDM temperature sensors, in degrees Celsius."""
import ctypes as c

UINT = c.c_uint32


class Adapter(c.Structure):
    _fields_ = [('handle', UINT), ('luid', UINT * 2), ('sources', UINT), ('preferred', UINT)]


class AdapterList(c.Structure):
    _fields_ = [('count', UINT), ('items', Adapter * 16)]


class Performance(c.Structure):
    _fields_ = [('index', UINT), ('clocks_and_bandwidth', c.c_uint64 * 5),
                ('fan', UINT), ('power', UINT), ('temperature', UINT), ('override', c.c_byte)]


class Query(c.Structure):
    _fields_ = [('handle', UINT), ('kind', UINT), ('data', c.c_void_p), ('size', UINT)]


def gpu_temperatures():
    readings = []
    try:
        driver = c.WinDLL('gdi32.dll')
        close = driver.D3DKMTCloseAdapter
        query = driver.D3DKMTQueryAdapterInfo
        adapters = AdapterList()
        if driver.D3DKMTEnumAdapters(c.byref(adapters)) != 0:
            return []
        handles = [a.handle for a in adapters.items[:adapters.count] if a.handle]
        try:
            for handle in handles:
                perf = Performance()
                # KMTQAITYPE_ADAPTERPERFDATA, d3dkmthk.h
                request = Query(handle, 62, c.addressof(perf), c.sizeof(perf))
                if query(c.byref(request)) == 0 and 10 < perf.temperature < 1500:
                    readings.append(perf.temperature / 10)
        finally:
            for handle in handles:
                close(c.byref(UINT(handle)))
    except (AttributeError, OSError):
        pass
    return readings
