// Minimal stand-in for the dashboard runtime the page was first built on.
// The page calls dash.draw / dash.data / dash.calc / dash.colors / dash.setLink;
// data comes from data/<id>.json files ({rows, meta}) written by export_dashboard.py.
(() => {
  const DATASETS = ['summary', 'hourly', 'category_index', 'daily_market', 'movers', 'fast_gold',
    'fast_turnover', 'underpriced', 'alerts', 'swings', 'sell_timing', 'item_history', 'prof_raw',
    'prof_crafts', 'prof_uses', 'prof_patterns', 'arbitrage', 'item_info', 'class_gear', 'disenchant', 'de_mats', 'de_days'];
  const state = new Map(DATASETS.map((id) => [id, { status: 'loading', data: null }]));
  const calcs = new Map();
  const draws = new Map();

  function data(id) {
    if (calcs.has(id)) {
      const c = calcs.get(id);
      const ins = c.inputs.map(data);
      if (ins.some((d) => d.status === 'loading')) return { status: 'loading', data: null };
      if (ins.some((d) => d.status !== 'ok')) return { status: 'error', data: null };
      if (!c.cache) {
        try { c.cache = { status: 'ok', data: c.fn(...ins.map((d) => d.data)) }; }
        catch (e) { console.error('calc', id, e); c.cache = { status: 'error', data: null }; }
      }
      return c.cache;
    }
    return state.get(id) || { status: 'missing', data: null };
  }

  function render(name) {
    const fn = draws.get(name);
    if (!fn) return;
    document.querySelectorAll(`[data-draw="${name}"]`).forEach((el) => {
      try { fn(el); } catch (e) { console.error('draw', name, e); }
    });
  }
  const renderAll = () => draws.forEach((_, name) => render(name));

  function draw(name, fn) {
    if (fn) draws.set(name, fn);
    if (document.readyState === 'loading') return;   // first full render happens on DOMContentLoaded
    render(name);
  }

  let pending = 0;
  const scheduleAll = () => { if (!pending) pending = requestAnimationFrame(() => { pending = 0; renderAll(); }); };

  DATASETS.forEach((id) => {
    fetch(`data/${id}.json`, { cache: 'no-cache' })
      .then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then((j) => state.set(id, { status: 'ok', data: j.rows || [] }))
      .catch((e) => { console.error('load', id, e); state.set(id, { status: 'error', data: null }); })
      .finally(() => { calcs.forEach((c) => { c.cache = null; }); scheduleAll(); });
  });

  document.addEventListener('DOMContentLoaded', renderAll);
  let rt;
  window.addEventListener('resize', () => { clearTimeout(rt); rt = setTimeout(renderAll, 150); });

  window.dash = {
    draw,
    data,
    calc: (id, cfg) => { calcs.set(id, { inputs: cfg.inputs || [], fn: cfg.fn, cache: null }); },
    colors: ['#3b6fd8', '#e0782f', '#2a9d6f', '#c2417a', '#8b5cf6', '#1597a5', '#b8902a', '#6b7a90'],
    setLink: (id) => { try { history.replaceState(null, '', '#' + id); } catch (e) { /* ignore */ } },
  };
})();
