/* Runs the learner's Python for real, in the browser, with Pyodide, and records what actually happened line by line.
   Nothing here is simulated: if the runtime cannot load, the page is told so and shows no result. */
const CDN = 'https://cdn.jsdelivr.net/pyodide/v0.26.4/full/';
let py = null, out = [], outSize = 0;
const PY = `
import sys, json
MAX_STEPS = 1500
class _Stop(BaseException): pass
def _short(v, n=60):
    try: s = repr(v)
    except Exception: s = '<unprintable>'
    return s if len(s) <= n else s[:n-1] + '…'
def _snap(frame):
    d = {}
    for k, v in list(frame.f_locals.items()):
        if k.startswith('__') or callable(v) and getattr(v, '__module__', '') in ('builtins',) : continue
        if isinstance(v, type(sys)): continue
        if len(d) >= 12: break
        try: size = sys.getsizeof(v)
        except Exception: size = 0
        d[k] = [type(v).__name__, _short(v), size]
    return d
def run_traced(code):
    steps = []; info = {'truncated': False, 'error': None}
    def stack_of(f):
        names = []
        while f is not None:
            if f.f_code.co_filename == '<student>': names.append(f.f_code.co_name if f.f_code.co_name != '<module>' else 'main')
            f = f.f_back
        return names[::-1]
    def tracer(frame, event, arg):
        if frame.f_code.co_filename != '<student>': return None
        if event in ('line', 'call', 'return', 'exception'):
            if len(steps) >= MAX_STEPS:
                info['truncated'] = True
                raise _Stop()
            st = stack_of(frame)
            rec = {'e': event, 'l': frame.f_lineno, 's': st, 'v': _snap(frame)}
            if event == 'return': rec['r'] = _short(arg)
            if event == 'exception': rec['x'] = type(arg[0]).__name__ + ': ' + str(arg[1])
            steps.append(rec)
        return tracer
    try:
        compiled = compile(code, '<student>', 'exec')
    except SyntaxError as e:
        info['error'] = {'type': 'SyntaxError', 'message': e.msg, 'line': e.lineno}
        return json.dumps({'steps': steps, **info})
    g = {'__name__': '__main__'}
    sys.settrace(tracer)
    try:
        exec(compiled, g)
    except _Stop:
        pass
    except BaseException as e:
        tb = e.__traceback__; line = None
        while tb is not None:
            if tb.tb_frame.f_code.co_filename == '<student>': line = tb.tb_lineno
            tb = tb.tb_next
        info['error'] = {'type': type(e).__name__, 'message': str(e), 'line': line}
    finally:
        sys.settrace(None)
    return json.dumps({'steps': steps, **info})
`;
function take(line) { if (outSize >= 20000) return; const t = String(line).slice(0, 20000 - outSize); out.push(t); outSize += t.length + 1; }
self.onmessage = async ({ data }) => {
  if (data.type !== 'run') return;
  try {
    if (!py) {
      try { new WebAssembly.Module(new Uint8Array([0, 97, 115, 109, 1, 0, 0, 0])); }
      catch (e) { self.postMessage({ type: 'failed', message: 'WebAssembly is blocked by this site\'s Content Security Policy: ' + (e && e.message || e) }); return; }
      self.postMessage({ type: 'state', state: 'loading' });
      importScripts(CDN + 'pyodide.js');
      py = await loadPyodide({ indexURL: CDN, stdout: take, stderr: take });
      await py.runPythonAsync(PY);
    }
    out = []; outSize = 0;
    self.postMessage({ type: 'state', state: 'running' });
    const json = py.globals.get('run_traced')(data.code);
    self.postMessage({ type: 'result', trace: JSON.parse(json), stdout: out.join('\n') });
  } catch (error) {
    self.postMessage({ type: 'failed', message: String(error && error.message || error) });
  }
};
