#!/usr/bin/env node
/**
 * 商品期货交割压力与月差机会分析 · 包内单日数据采集与标准合约配对（V1.0，子任务2）
 * 只采集 + 配对 + 记录缺口，不做任何判断、不写文档、不下单。无外部依赖（Node 22+ 内置模块）。
 *
 * 用法:
 *   node scripts/fetch.mjs --out <out.json> [--date YYYYMMDD] [--product CU,RB,M] [--contract M2701]
 *   --date      缺省为上海当日；显式日期不做替换（非交易日或日线未更新 → 明示缺口与最后数据日期）
 *   --product   缺省 CU,RB,M；可用逗号/空格分隔或重复给出
 *   --contract  可选，逗号分隔或重复；限定近月，不替换、不自动改选其他合约
 *   --out       必填，新 JSON 路径（后续 python 扫描读取）
 *
 * 数据源: 本机 QuantStudio 官方 RPC pandaMcp/databaseFetch + pandaMcp/databaseQuery（PandaData 国内数据）。
 *   传输: 默认用 Node 内置 fetch 直连本机（POST ${baseUrl}/api/<endpoint>），不加载外部模块，无新依赖。
 *         地址优先级 QS_BASE_URL / QUANTSTUDIO_BASE_URL > config.json 的 baseUrl > 缺省 http://127.0.0.1:3097，
 *         只接受 http://127.0.0.1:<port>（1-65535，可带末尾 /）；不读 sessionId、不碰令牌、不附副本。
 *         仍兼容显式 QS_CLIENT_MJS / QUANTSTUDIO_CLIENT_MJS，但仅显式指定时才 import 该模块，不默认加载。
 *
 * 口径要点（与既有研究一致）:
 *   D       = 交割月前一月最后交易日（交易日历 SH；逐月核验 D 所在月是否完整）
 *   近月    = D 的关键锚点交易日 W25 = D-25（按交易日倒数）；仅 offset_td ∈ [-25,-7] 具备"首警"资格，
 *             offset_td ∈ [-6,0] 只展示；不在 [D-25,D] 内一律不评估，绝不当作"安全"。
 *   首警规则亦写入输出 rules 字段，供扫描模块引用。
 *   缺报日保持缺失（不填 0）；报零是显式 0，单独标注；错误写成 error/status，不写成 0。
 *   日线每对每次请求 ≤10 个交易日，失败时二分区间重试；仓单回看 ≥90 交易日（实现 100 交易日）、库存回看足够多期（60 交易日）。
 *   所有数据仅保留 date ≤ as_of 的行；交易日历可含未来。
 *
 * 输出 JSON（schema=futures-warehouse-squeeze/fetch-input/v1）键结构:
 *   { schema, generated_at, request, rules, as_of, calendar{...}, source_summary{...},
 *     products{ CU|RB|M: { product, suffix, delivery_cycle, pairs[{ near, far, delivery_month, yymm, D, W25,
 *       window{start,end,trading_days}, offset_td, in_window, phase, alert_eligible, display_only,
 *       daily{requests,errors,status,rows,by_symbol,common_dates,missing_*,duplicates},
 *       virtual_ratio{...}, calendar_arbitrage{date,rows,value,cross_check,status,error}, gaps[] }],
 *       candidates[...], uncovered_reason, uncovered_detail, warehouse_receipt{rows,dates,missing_days,zero_dates,last_date,...},
 *       inventory{ periodic_series:true, obs_count, obs_interval_trading_days, trading_days_since_last_obs,
 *                  rows, dates, last_date, ... }, lookback, gaps[] } },
 *     gaps[], errors[] }
 *   仓单/库存为品种级整段序列（按 underlying_symbol 归属），日线/比值/跨期价差为单对级。
 */

import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { randomUUID } from 'node:crypto';
import { pathToFileURL, fileURLToPath } from 'node:url';
import { setTimeout as sleep } from 'node:timers/promises';

const PKG_ROOT = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const SCHEMA = 'futures-warehouse-squeeze/fetch-input/v1';
const TZ = 'Asia/Shanghai';
const PRODUCTS = ['CU', 'RB', 'M'];
const SPEC = {
  CU: { suffix: '.SHF', cycle: ['01', '02', '03', '04', '05', '06', '07', '08', '09', '10', '11', '12'] },
  RB: { suffix: '.SHF', cycle: ['01', '05', '10'] },
  M: { suffix: '.DCE', cycle: ['01', '05', '09'] },
};
const FIELDS = {
  get_future_daily: ['date', 'symbol', 'settlement', 'open_interest', 'volume', 'day_session_open'],
  get_future_virtual_ratio: ['date', 'symbol', 'ratio'],
  get_future_warehouse_receipt: ['date', 'underlying_symbol', 'wr_lot_quantity'],
};
const SHORT = {
  get_trade_cal: 'cal', get_future_daily: 'day', get_future_virtual_ratio: 'vr',
  get_future_warehouse_receipt: 'wr', get_future_inventory: 'inv', get_future_calendar_arbitrage: 'xarb',
};
const LIMITS = {
  calendarLookbackNaturalDays: 160,
  calendarForwardMonths: 4,
  alertFromTd: -25, alertToTd: -7,
  dailyChunkTradingDays: 10,
  ratioMaxChunkTradingDays: 40,
  receiptLookbackTradingDays: 100,
  inventoryLookbackTradingDays: 60,
  inventoryStaleTradingDays: 20,
  pageLimit: 5000, maxPages: 200,
  xarbTolerance: 0.011,
  rpcTries: 2, retryDelayMs: 1200, rpcTimeoutMs: 20000,
  maxErrorEntries: 20,
};
const RULES = {
  D: '交割月前一月最后交易日（SH 交易日历；D 所在月须核验完整）',
  window: '仅当 W25 = D-25 ≤ as_of ≤ D（交易日 offset_td ∈ [-25,0]）才评估该标准合约对',
  first_alert: '仅 offset_td ∈ [-25,-7] 具备首警资格（alert_eligible=true）',
  display_only: 'offset_td ∈ [-6,0] 只展示（display_only=true），不产生首警',
  outside_window: '不在 [D-25,D] 内不评估，也不当作安全；在 candidates 中给出 status/reason',
  missing: '缺报保持缺失（不写 0）；报零是显式 0 并列入 zero_dates；接口/校验错误写入 error/status，不写成 0',
  lookback: `仓单回看 ${LIMITS.receiptLookbackTradingDays} 个交易日（≥90），库存回看 ${LIMITS.inventoryLookbackTradingDays} 个交易日；日线自 D-26 至 as_of，每次 ≤${LIMITS.dailyChunkTradingDays} 个交易日`,
};

// ---------------------------------------------------------------- 基础工具
function usage() {
  return [
    '用法: node scripts/fetch.mjs --out <out.json> [--date YYYYMMDD] [--product CU,RB,M] [--contract M2701]',
    '  --date 默认上海当日；显式日期不替换；--product 默认 CU,RB,M；--contract 限定近月不替换；--out 必填',
  ].join('\n');
}

function parseArgs(argv) {
  const a = { date: null, products: null, contracts: [], out: null, help: false };
  for (let i = 0; i < argv.length; i++) {
    const tok = argv[i];
    const eq = tok.indexOf('=');
    const key = eq > 0 ? tok.slice(0, eq) : tok;
    const inline = eq > 0 ? tok.slice(eq + 1) : null;
    const take = () => {
      if (inline != null) return inline;
      if (i + 1 >= argv.length) throw new Error(`缺少参数值: ${key}`);
      return argv[++i];
    };
    const split = v => v.split(/[,;\s]+/).filter(Boolean);
    if (key === '--date') a.date = take().trim();
    else if (key === '--product') a.products = [...(a.products || []), ...split(take())];
    else if (key === '--contract') a.contracts.push(...split(take()));
    else if (key === '--out') a.out = take().trim();
    else if (key === '--help' || key === '-h') a.help = true;
    else throw new Error(`未知参数: ${tok}`);
  }
  return a;
}

const isDate8 = s => {
  if (!/^\d{8}$/.test(s || '')) return false;
  const y = +s.slice(0, 4), m = +s.slice(4, 6), d = +s.slice(6, 8);
  const t = new Date(Date.UTC(y, m - 1, d));
  return t.getUTCFullYear() === y && t.getUTCMonth() === m - 1 && t.getUTCDate() === d;
};
const dateMs = s => Date.UTC(+s.slice(0, 4), +s.slice(4, 6) - 1, +s.slice(6, 8));
const msDate = ms => new Date(ms).toISOString().slice(0, 10).replace(/-/g, '');
const addDays = (s, n) => msDate(dateMs(s) + n * 86400000);
const monthDays = ym => new Date(Date.UTC(+ym.slice(0, 4), +ym.slice(4, 6), 0)).getUTCDate();
const monthEnd = ym => ym + String(monthDays(ym)).padStart(2, '0');
const addMonths = (ym, k) => {
  let y = +ym.slice(0, 4), m = +ym.slice(4, 6) - 1 + k;
  y += Math.floor(m / 12); m = ((m % 12) + 12) % 12;
  return String(y) + String(m + 1).padStart(2, '0');
};
const isoMonth = ym => `${ym.slice(0, 4)}-${ym.slice(4, 6)}`;
const nextCycleDelivery = (cycle, ym) => {
  const base = +ym;
  for (let y = +ym.slice(0, 4); y <= +ym.slice(0, 4) + 3; y++) {
    for (const c of cycle) {
      const v = y * 100 + (+c);
      if (v > base) return String(y) + c;
    }
  }
  throw new Error('delivery cycle exhausted');
};
const ndate = v => {
  if (v == null) return '';
  const s = String(v).trim().replace(/[-/]/g, '').slice(0, 8);
  return /^\d{8}$/.test(s) ? s : '';
};
const num = v => {
  if (v == null) return null;
  if (typeof v === 'number') return Number.isFinite(v) ? v : null;
  const s = String(v).trim();
  if (!s) return null;
  const n = Number(s);
  return Number.isFinite(n) ? n : null;
};
const shanghaiToday = () => new Intl.DateTimeFormat('en-CA', {
  timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit',
}).format(new Date()).replace(/-/g, '');
const byDateAsc = (a, b) => { const x = ndate(a.date), y = ndate(b.date); return x < y ? -1 : x > y ? 1 : 0; };
const dupKeys = (rows, keyFn) => {
  const seen = new Map(); const dups = [];
  for (const r of rows) { const k = keyFn(r); const n = (seen.get(k) || 0) + 1; seen.set(k, n); if (n === 2) dups.push(k); }
  return dups;
};
const uniqueSorted = arr => [...new Set(arr)].sort();
/** 错误脱敏：绝不透传令牌/长凭证串；截断到 240 字符。 */
function safeError(err) {
  const raw = err && (err.message || String(err));
  const message = String(raw ?? 'unknown').replace(/\s+/g, ' ').replace(/[A-Za-z0-9_-]{32,}/g, '<redacted>').slice(0, 240);
  return { name: (err && err.name) || 'Error', code: (err && err.code) || null, message };
}
const isFatalError = err => /reauth|unauthor|401|permission|forbidden|EPERM|EACCES/i.test(String(err && err.message)) || err?.status === 401;

// ---------------------------------------------------------------- 本机 QuantStudio RPC（内置 fetch，不默认加载外部模块）
const RPC_ENDPOINTS = new Set(['pandaMcp/databaseFetch', 'pandaMcp/databaseQuery']);
const DEFAULT_BASE_URL = 'http://127.0.0.1:3097';
const HOME_CONFIG = path.join(os.homedir(), '.local/share/quantstudio-headless/config.json');
const BASE_URL_RE = /^http:\/\/127\.0\.0\.1:([1-9]\d{0,4})\/?$/;
let rpcFn = null;
let baseUrl = '';
let clientInfo = null;

/** 只接受 http://127.0.0.1:<port>（1-65535，可带末尾 /）；拒绝其他主机、凭据、路径、查询与片段。 */
function normalizeBaseUrl(raw, source) {
  const text = String(raw ?? '').trim();
  const hint = '只接受 http://127.0.0.1:<port>（1-65535），不接受其他主机、凭据、路径、查询或片段';
  if (!text) throw new Error(`${source} 为空：需为 http://127.0.0.1:<port>`);
  const m = BASE_URL_RE.exec(text);
  if (!m) throw new Error(`${source} 不合法（${hint}）`);   // 不回显输入原文，避免带出查询串或凭据
  const port = Number(m[1]);
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error(`${source} 端口超出 1-65535：${port}`);
  return `http://127.0.0.1:${port}`;
}

/** 读 config.json 的 baseUrl（只取 baseUrl 一个字段，不读、不打印其他字段）。 */
function configBaseUrl(cfgPath) {
  let cfg;
  try { cfg = JSON.parse(fs.readFileSync(cfgPath, 'utf8')); } catch { throw new Error(`config.json 无法解析：${cfgPath}`); }
  const raw = cfg && typeof cfg.baseUrl === 'string' ? cfg.baseUrl : '';
  if (!raw) throw new Error(`config.json 缺少 baseUrl：${cfgPath}`);
  return normalizeBaseUrl(raw, 'config.json 的 baseUrl');
}

/** 内置最小 HTTP 传输：POST ${baseUrl}/api/<endpoint>，校验协议帧后取 result.value；禁止重定向。 */
async function builtinRpc(endpoint, args) {
  if (!RPC_ENDPOINTS.has(endpoint)) throw new Error(`不允许的 RPC 端点：${endpoint}`);
  const rpcId = randomUUID();
  let res;
  try {
    res = await fetch(`${baseUrl}/api/${endpoint}`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ type: 'client-request', rpcId, method: endpoint, payload: { args } }),
      redirect: 'error',
      signal: AbortSignal.timeout(LIMITS.rpcTimeoutMs),
    });
  } catch (err) {
    const name = err?.name || '';
    if (name === 'TimeoutError' || name === 'AbortError') {
      throw new Error(`${endpoint} 连接本机 QuantStudio 超时（>${LIMITS.rpcTimeoutMs}ms）：确认 QuantStudio 正在运行，且已在 设置 → PandaData 登录`);
    }
    if (/redirect/i.test(String(err?.cause?.message || ''))) {
      throw new Error(`${endpoint} 收到重定向，已按策略拒绝跟随：${baseUrl} 应为本机 QuantStudio 地址`);
    }
    const why = {
      ECONNREFUSED: '本机端口未监听', ENOTFOUND: '地址解析失败', ETIMEDOUT: '连接超时',
      ECONNRESET: '连接被重置', ECONNABORTED: '连接中断', EHOSTUNREACH: '主机不可达', EPIPE: '连接已断开',
    }[String(err?.cause?.code || '')] || '网络不可用';
    throw new Error(`${endpoint} 无法连接本机 QuantStudio（${baseUrl}）：确认 QuantStudio 正在运行（${why}）`);
  }
  if (!res.ok) {
    const hint = res.status === 401 || res.status === 403
      ? '未登录或无权限，请在 QuantStudio 设置 → PandaData 完成登录'
      : res.status === 404 ? '该端点在当前 QuantStudio 不可用' : '本机服务返回错误';
    throw Object.assign(new Error(`${endpoint} HTTP ${res.status}：${hint}`), { status: res.status });
  }
  let frame;
  try { frame = await res.json(); } catch { throw new Error(`${endpoint} 响应不是合法 JSON：${baseUrl} 可能不是本机 QuantStudio`); }
  if (frame?.type !== 'server-response' || frame?.rpcId !== rpcId || typeof frame?.result?.ok !== 'boolean') {
    throw new Error(`${endpoint} 响应帧不匹配（type/rpcId/result）：${baseUrl} 可能不是本机 QuantStudio`);
  }
  if (frame.result.ok !== true) {
    const raw = `${frame.result.error?.code ?? ''} ${frame.result.error?.message ?? ''}`.toLowerCase();
    if (/reauth|unauthor|session|401|登录/.test(raw)) {
      throw new Error(`${endpoint} 需要重新登录（reauth_required）：请在 QuantStudio 设置 → PandaData 重新登录后再试`);
    }
    if (/data_permission|permission|forbidden|not allowed|403/.test(raw)) {
      throw new Error(`${endpoint} 无权限（permission_denied）：请在 QuantStudio 确认 PandaData 数据权限`);
    }
    throw new Error(`${endpoint} 返回错误（普通错误，已省略原始细节）：请在本机 QuantStudio 查看该数据源状态`);
  }
  return frame.result.value;
}

async function initClient() {
  const envBase = process.env.QS_BASE_URL || process.env.QUANTSTUDIO_BASE_URL || '';
  const envClient = process.env.QS_CLIENT_MJS || process.env.QUANTSTUDIO_CLIENT_MJS || '';
  if (envBase) {
    // 1) 显式 base URL：内置传输，优先级最高
    const envBaseName = process.env.QS_BASE_URL ? 'QS_BASE_URL' : 'QUANTSTUDIO_BASE_URL';
    baseUrl = normalizeBaseUrl(envBase, envBaseName);
    rpcFn = (_ctx, endpoint, args) => builtinRpc(endpoint, args);
    clientInfo = { baseUrl, clientFrom: 'env-base-url', transport: 'builtin', config: null };
    return clientInfo;
  }
  if (envClient) {
    // 2) 显式 client.mjs：保留旧兼容，仅显式指定时才 import
    const clientPath = path.resolve(envClient);
    if (!fs.existsSync(clientPath)) throw new Error(`QS_CLIENT_MJS 指向的文件不存在：${clientPath}`);
    const cfgPath = [path.join(path.dirname(clientPath), 'config.json'), HOME_CONFIG].find(p => fs.existsSync(p));
    baseUrl = cfgPath ? configBaseUrl(cfgPath) : DEFAULT_BASE_URL;
    const mod = await import(pathToFileURL(clientPath).href);
    if (typeof mod.rpc !== 'function') throw new Error('client.mjs 未导出 rpc');
    rpcFn = mod.rpc;
    clientInfo = { baseUrl, clientFrom: 'env-client', transport: 'external-module', config: cfgPath || null };
    return clientInfo;
  }
  // 3) 可选本机 config.json 的 baseUrl；缺省内置传输 + 默认地址
  const cfgPath = fs.existsSync(HOME_CONFIG) ? HOME_CONFIG : null;
  baseUrl = cfgPath ? configBaseUrl(cfgPath) : DEFAULT_BASE_URL;
  rpcFn = (_ctx, endpoint, args) => builtinRpc(endpoint, args);
  clientInfo = { baseUrl, clientFrom: cfgPath ? 'config' : 'default', transport: 'builtin', config: cfgPath };
  return clientInfo;
}

// ---------------------------------------------------------------- 源级统计
const tracker = new Map();
function record(method, ok, rows, error, label, dateField) {
  let s = tracker.get(method);
  if (!s) {
    s = { method, calls: 0, ok_calls: 0, failed_calls: 0, rows: 0, first_date: null, last_date: null, errors: [] };
    tracker.set(method, s);
  }
  s.calls++;
  if (ok) {
    s.ok_calls++; s.rows += rows.length;
    for (const r of rows) {
      const d = ndate(r[dateField || 'date']);
      if (!d) continue;
      if (!s.first_date || d < s.first_date) s.first_date = d;
      if (!s.last_date || d > s.last_date) s.last_date = d;
    }
  } else {
    s.failed_calls++;
    if (s.errors.length < LIMITS.maxErrorEntries) s.errors.push({ label, ...(error || { message: 'unknown' }) });
  }
}

function cacheName(method, params) {
  const codes = [];
  for (const k of ['symbol', 'underlying_symbol', 'contract_symbol_1', 'contract_symbol_2']) {
    const v = params[k];
    if (v == null) continue;
    if (Array.isArray(v)) codes.push(...v); else codes.push(v);
  }
  const sym = codes.map(s => String(s).replace(/[^A-Za-z0-9]/g, '')).join('-');
  const a = params.start_date || params.date || '';
  const b = params.end_date || params.date || '';
  return ['wsq', SHORT[method] || method, a, b, sym].filter(Boolean).join('_').replace(/[^A-Za-z0-9_-]/g, '').slice(0, 120);
}

/** databaseFetch + databaseQuery 分页全量读取，逐页校验行数；只有 rowCount/rows/total 全一致才算成功。 */
async function apiFetch(label, method, params, dateField = 'date', tries = LIMITS.rpcTries) {
  const input = {
    name: label, kind: 'timeseries', dateColumn: dateField, ttlSeconds: 86400,
    source: { kind: 'pandadata', method, params },
  };
  let lastErr = null;
  for (let attempt = 1; attempt <= tries; attempt++) {
    try {
      const summary = await rpcFn({ baseUrl }, 'pandaMcp/databaseFetch', { input });
      if (!summary || typeof summary.id !== 'string' || typeof summary.rowCount !== 'number') {
        throw new Error('databaseFetch: 响应缺少 id/rowCount');
      }
      const rows = [];
      let offset = 0, total = null, pages = 0;
      for (;;) {
        const res = await rpcFn({ baseUrl }, 'pandaMcp/databaseQuery', {
          input: { id: summary.id, limit: LIMITS.pageLimit, offset, refresh: false },
        });
        if (!res || !Array.isArray(res.rows) || typeof res.total !== 'number') {
          throw new Error('databaseQuery: 分页响应结构异常');
        }
        if (total === null) total = res.total;
        else if (res.total !== total) throw new Error(`databaseQuery: total 在分页间变化 ${total} -> ${res.total}`);
        if (res.rows.length === 0 && offset < total) throw new Error(`databaseQuery: 空页 offset=${offset} total=${total}`);
        if (offset + res.rows.length > total) throw new Error(`databaseQuery: 页超界 offset=${offset} rows=${res.rows.length} total=${total}`);
        rows.push(...res.rows);
        offset += res.rows.length;
        pages++;
        if (offset >= total) break;
        if (pages > LIMITS.maxPages) throw new Error('databaseQuery: 分页次数超上限');
      }
      if (rows.length !== total) throw new Error(`行数不一致: 累加 ${rows.length} != total ${total}`);
      if (total !== summary.rowCount) throw new Error(`行数不一致: databaseFetch rowCount ${summary.rowCount} != 查询 ${total}`);
      record(method, true, rows, null, label, dateField);
      return {
        ok: true, rows, meta: {
          method, params, dataset_id: summary.id, row_count: summary.rowCount,
          columns: Array.isArray(summary.columns) ? summary.columns : null,
          fetched_at: summary.fetchedAt || null, expires_at: summary.expiresAt || null, pages,
        },
      };
    } catch (err) {
      lastErr = err;
      const se = safeError(err);
      if (isFatalError(err)) {
        record(method, false, [], se, label, dateField);
        return { ok: false, rows: [], error: se, meta: { method, params } };
      }
      if (attempt < tries) await sleep(LIMITS.retryDelayMs * attempt);
    }
  }
  const se = safeError(lastErr);
  record(method, false, [], se, label, dateField);
  return { ok: false, rows: [], error: se, meta: { method, params } };
}

/** 交易日分块取数（每块 ≤maxChunkTd 个交易日）；块失败时二分重试，记录每块结果与错误。 */
async function fetchChunked(method, makeParams, days, dateField = 'date', tries = LIMITS.rpcTries, maxChunkTd = LIMITS.dailyChunkTradingDays) {
  const out = { rows: [], requests: [], errors: [] };
  const go = async slice => {
    const range = { start_date: slice[0], end_date: slice[slice.length - 1] };
    const params = { ...makeParams(), ...range, ...(FIELDS[method] ? { fields: FIELDS[method] } : {}) };
    const res = await apiFetch(cacheName(method, params), method, params, dateField, tries);
    out.requests.push({
      start_date: range.start_date, end_date: range.end_date, trading_days: slice.length,
      ok: res.ok, row_count: res.ok ? res.rows.length : 0,
      ...(res.ok ? {} : { error: res.error }),
    });
    if (res.ok) { out.rows.push(...res.rows); return; }
    if (slice.length <= 1) { out.errors.push({ start_date: range.start_date, end_date: range.end_date, error: res.error }); return; }
    const mid = Math.ceil(slice.length / 2);
    await go(slice.slice(0, mid));
    await go(slice.slice(mid));
  };
  for (let i = 0; i < days.length; i += maxChunkTd) await go(days.slice(i, i + maxChunkTd));
  return out;
}

// ---------------------------------------------------------------- 交易日历（SH）
async function loadCalendar(asOf) {
  const month0 = asOf.slice(0, 6);
  const plan = [{
    tag: 'lookback_and_current',
    start: addDays(asOf, -LIMITS.calendarLookbackNaturalDays),
    end: monthEnd(month0),
  }];
  for (let k = 1; k <= LIMITS.calendarForwardMonths; k++) {
    const m = addMonths(month0, k);
    plan.push({ tag: `forward_${k}`, month: m, start: m + '01', end: monthEnd(m) });
  }
  const days = new Map(); // date -> is_trade
  const blocks = [];
  const conflicts = [];
  let invalidRows = 0;
  let forwardBlocked = false;
  for (const b of plan) {
    if (b.tag.startsWith('forward') && forwardBlocked) {
      blocks.push({ tag: b.tag, start: b.start, end: b.end, ok: false, skipped: true, row_count: 0,
        error: { name: 'Skipped', code: null, message: '前序未来月份日历请求失败，跳过后续未来月份' } });
      continue;
    }
    const params = {
      exchange: 'SH', start_date: b.start, end_date: b.end, is_trading_day: null,
      fields: ['nature_date', 'exchange', 'is_trade'],
    };
    const res = await apiFetch(cacheName('get_trade_cal', params), 'get_trade_cal', params, 'nature_date', LIMITS.rpcTries);
    blocks.push({
      tag: b.tag, start: b.start, end: b.end, ok: res.ok, row_count: res.ok ? res.rows.length : 0,
      pages: res.ok ? res.meta.pages : 0, ...(res.ok ? {} : { error: res.error }),
    });
    if (!res.ok) { if (b.tag.startsWith('forward')) forwardBlocked = true; continue; }
    for (const row of res.rows) {
      const d = ndate(row.nature_date);
      const ex = row.exchange == null ? '' : String(row.exchange).toUpperCase();
      const it = Number(row.is_trade);
      if (!d || (it !== 0 && it !== 1) || (ex && ex !== 'SH')) { invalidRows++; continue; }
      const prev = days.get(d);
      if (prev !== undefined && prev !== it) { if (!conflicts.includes(d)) conflicts.push(d); continue; }
      days.set(d, it);
    }
  }
  const rows = [...days.entries()].sort((a, b) => (a[0] < b[0] ? -1 : 1))
    .map(([d, it]) => ({ nature_date: d, exchange: 'SH', is_trade: it }));
  const tds = rows.filter(r => r.is_trade === 1).map(r => r.nature_date);

  const months = [];
  for (let k = 0; k <= LIMITS.calendarForwardMonths; k++) {
    const m = addMonths(month0, k);
    const total = monthDays(m);
    const missing = [];
    const trading = [];
    for (let d = 1; d <= total; d++) {
      const key = m + String(d).padStart(2, '0');
      if (!days.has(key)) missing.push(key);
      if (days.get(key) === 1) trading.push(key);
    }
    months.push({
      month: m, natural_days: total, rows_present: total - missing.length,
      trading_days: trading.length, complete: missing.length === 0, missing,
      first_trading_day: trading[0] || null, last_trading_day: trading[trading.length - 1] || null,
    });
  }
  return {
    exchange: 'SH',
    params_template: { exchange: 'SH', is_trading_day: null, fields: ['nature_date', 'exchange', 'is_trade'] },
    date_column: 'nature_date',
    range: rows.length ? { start: rows[0].nature_date, end: rows[rows.length - 1].nature_date } : null,
    rows,
    trading_days: tds,
    trading_day_count: tds.length,
    months,
    month_by_key: Object.fromEntries(months.map(m => [m.month, m])),
    blocks,
    conflicts,
    invalid_rows: invalidRows,
    errors: blocks.filter(b => !b.ok && !b.skipped).map(b => ({ tag: b.tag, ...b.error })),
  };
}

// ---------------------------------------------------------------- 合约配对
function evaluateCandidates(code, ctx) {
  const spec = SPEC[code];
  const out = [];
  for (let k = 0; k <= LIMITS.calendarForwardMonths; k++) {
    const dm = addMonths(ctx.month0, k);
    const nearDelivery = addMonths(dm, 1);
    if (!spec.cycle.includes(nearDelivery.slice(4, 6))) continue;
    const farDelivery = nextCycleDelivery(spec.cycle, nearDelivery);
    const near = code + nearDelivery.slice(2) + spec.suffix;
    const far = code + farDelivery.slice(2) + spec.suffix;
    const c = {
      delivery_month: nearDelivery, delivery: isoMonth(nearDelivery), yymm: nearDelivery.slice(2),
      near, far, far_delivery_month: farDelivery,
      D: null, W25: null, offset_td: null, offset_ref_td: null,
      in_window: false, phase: null, alert_eligible: false, display_only: false,
      status: 'unresolved', reason: null,
    };
    const chk = ctx.monthChecks[dm];
    if (!chk || !chk.complete) {
      c.reason = chk ? `calendar_month_incomplete:${dm}` : `calendar_month_unavailable:${dm}`;
      out.push(c); continue;
    }
    const D = chk.last_trading_day;
    if (!D) { c.reason = `no_trading_day_in_D_month:${dm}`; out.push(c); continue; }
    c.D = D;
    const iD = ctx.idxOf.get(D);
    const iW = iD - 25;
    if (iW < 0) { c.reason = `calendar_lookback_too_short_for_W25:D=${D}`; out.push(c); continue; }
    c.W25 = ctx.tds[iW];
    if (ctx.idxT != null) c.offset_td = ctx.idxT - iD;
    if (ctx.refIdx != null) c.offset_ref_td = ctx.refIdx - iD;
    if (!ctx.isTd) {
      c.status = 'out_of_window'; c.reason = ctx.calKnown ? 'as_of_not_trading_day' : 'as_of_missing_from_calendar';
      out.push(c); continue;
    }
    const off = c.offset_td;
    if (off > 0) { c.status = 'out_of_window'; c.reason = 'after_D'; out.push(c); continue; }
    if (off < LIMITS.alertFromTd) { c.status = 'out_of_window'; c.reason = 'before_window_start'; out.push(c); continue; }
    c.in_window = true; c.status = 'in_window';
    c.alert_eligible = off >= LIMITS.alertFromTd && off <= LIMITS.alertToTd;
    c.display_only = off >= LIMITS.alertToTd + 1 && off <= 0;
    c.phase = c.alert_eligible ? 'first_alert_eligible' : 'display_only';
    out.push(c);
  }
  return out;
}

function applyContractFilter(code, cands, req) {
  if (!req.length) return cands;
  const wanted = req.map(r => r.yymm);
  const matched = cands.filter(c => wanted.includes(c.yymm));
  const hit = new Set(matched.map(c => c.yymm));
  for (const r of req) {
    if (hit.has(r.yymm)) continue;
    const spec = SPEC[code];
    const inCycle = spec.cycle.includes(r.yymm.slice(2));
    matched.push({
      delivery_month: inCycle ? null : null, delivery: null, yymm: r.yymm,
      near: code + r.yymm + spec.suffix, far: null, far_delivery_month: null,
      D: null, W25: null, offset_td: null, offset_ref_td: null,
      in_window: false, phase: null, alert_eligible: false, display_only: false,
      status: 'requested_contract_not_enumerated',
      reason: inCycle
        ? 'requested_contract_not_in_calendar_horizon'
        : 'requested_contract_not_in_delivery_cycle',
    });
  }
  return matched;
}

// ---------------------------------------------------------------- 单对采集
async function collectPair(code, cand, ctx) {
  const near = cand.near, far = cand.far;
  const pair = {
    delivery_month: cand.delivery_month, delivery: cand.delivery, yymm: cand.yymm,
    near, far, far_delivery_month: cand.far_delivery_month,
    D: cand.D, W25: cand.W25,
    offset_td: cand.offset_td, in_window: cand.in_window,
    phase: cand.phase, alert_eligible: cand.alert_eligible, display_only: cand.display_only,
    first_alert_rule: RULES.first_alert,
  };
  const pairGaps = [];
  const iD = ctx.idxOf.get(cand.D);
  const iT = ctx.idxT;
  const iStart = iD - 26;
  let windowDays = [];
  if (iStart < 0) {
    pairGaps.push({ code: 'calendar_lookback_too_short_for_D_minus_26', detail: `D=${cand.D} 需交易日索引≥26` });
  } else {
    windowDays = ctx.tds.slice(iStart, iT + 1);
  }
  pair.window = {
    start: windowDays[0] || null, end: windowDays[windowDays.length - 1] || null,
    trading_days: windowDays.length, D: cand.D, W25: cand.W25, as_of: ctx.asOf,
  };
  if (!windowDays.length) {
    pairGaps.push({ code: 'window_days_empty', detail: `D-26..${ctx.asOf} 无可用交易日（日历缺口）` });
  }

  // ---- 日线（两腿，自 D-26 至 as_of，每次 ≤10 交易日）
  const dailyRes = await fetchChunked('get_future_daily', () => ({ symbol: [near, far] }), windowDays, 'date',
    LIMITS.rpcTries, LIMITS.dailyChunkTradingDays);
  const dailyRows = dailyRes.rows.filter(r => { const d = ndate(r.date); return d && d <= ctx.asOf; }).sort(byDateAsc);
  const nearRows = dailyRows.filter(r => String(r.symbol) === near);
  const farRows = dailyRows.filter(r => String(r.symbol) === far);
  const unexpected = uniqueSorted(dailyRows.filter(r => ![near, far].includes(String(r.symbol))).map(r => String(r.symbol)));
  const nearDates = new Set(nearRows.map(r => ndate(r.date)));
  const farDates = new Set(farRows.map(r => ndate(r.date)));
  const commonDates = windowDays.filter(d => nearDates.has(d) && farDates.has(d));
  const missingNear = windowDays.filter(d => !nearDates.has(d));
  const missingFar = windowDays.filter(d => !farDates.has(d));
  const dailyDups = dupKeys(dailyRows, r => `${r.symbol}|${ndate(r.date)}`);
  const dailyBadDate = dailyRows.filter(r => !ndate(r.date)).length;
  const dailyInvalidValue = nearRows.concat(farRows).filter(r => num(r.settlement) === null).map(r => `${r.symbol}|${ndate(r.date)}`);
  const lastNear = nearRows.length ? ndate(nearRows[nearRows.length - 1].date) : null;
  const lastFar = farRows.length ? ndate(farRows[farRows.length - 1].date) : null;
  const dailyStatus = dailyRes.errors.length && !dailyRows.length ? 'error'
    : !dailyRows.length ? (dailyRes.errors.length ? 'error' : 'empty')
      : (missingNear.length || missingFar.length || dailyRes.errors.length || unexpected.length || dailyDups.length) ? 'partial' : 'ok';
  pair.daily = {
    method: 'get_future_daily',
    params: { symbol: [near, far], start_date: windowDays[0] || null, end_date: ctx.asOf, fields: FIELDS.get_future_daily },
    chunk_trading_days_max: LIMITS.dailyChunkTradingDays,
    requests: dailyRes.requests, errors: dailyRes.errors,
    status: dailyStatus,
    rows: dailyRows,
    by_symbol: {
      [near]: { symbol: near, rows: nearRows.length, dates: uniqueSorted([...nearDates]), first_date: nearRows.length ? ndate(nearRows[0].date) : null, last_date: lastNear, missing_days: missingNear },
      [far]: { symbol: far, rows: farRows.length, dates: uniqueSorted([...farDates]), first_date: farRows.length ? ndate(farRows[0].date) : null, last_date: lastFar, missing_days: missingFar },
    },
    expected_trading_days: windowDays,
    common_dates: commonDates,
    missing_as_of: !commonDates.includes(ctx.asOf),
    unexpected_symbols: unexpected,
    duplicate_keys: dailyDups,
    rows_bad_date: dailyBadDate,
    rows_null_settlement: dailyInvalidValue,
    symbol_checks: {
      near_matches_product_cycle: near.startsWith(code) && near.endsWith(SPEC[code].suffix) && SPEC[code].cycle.includes(cand.delivery_month.slice(4, 6)),
      far_matches_product_cycle: far.startsWith(code) && far.endsWith(SPEC[code].suffix) && SPEC[code].cycle.includes(cand.far_delivery_month.slice(4, 6)),
      far_after_near: cand.far_delivery_month > cand.delivery_month,
      near_date_le_as_of: nearRows.every(r => ndate(r.date) <= ctx.asOf),
      far_date_le_as_of: farRows.every(r => ndate(r.date) <= ctx.asOf),
    },
  };
  if (dailyRes.errors.length) {
    pairGaps.push({ code: 'daily_fetch_failed', detail: `失败分块 ${dailyRes.errors.length} 个`, ranges: dailyRes.errors.map(e => `${e.start_date}-${e.end_date}`) });
  }
  if (!dailyRows.length) pairGaps.push({ code: 'daily_no_rows', detail: `D-26..${ctx.asOf} 无日线数据` });
  if (missingNear.length || missingFar.length) {
    pairGaps.push({
      code: 'daily_missing_rows',
      detail: `近月缺 ${missingNear.length} 日（最后 ${lastNear || '无'}），远月缺 ${missingFar.length} 日（最后 ${lastFar || '无'}）`,
      last_date: { near: lastNear, far: lastFar },
    });
  }
  if (dailyRows.length && !commonDates.includes(ctx.asOf)) {
    pairGaps.push({
      code: 'daily_missing_as_of', detail: `${ctx.asOf} 日线未更新（两腿共同最后日期 ${commonDates[commonDates.length - 1] || '无'}）`,
      last_date: { near: lastNear, far: lastFar, common: commonDates[commonDates.length - 1] || null },
    });
  }
  if (unexpected.length) pairGaps.push({ code: 'daily_unexpected_symbols', detail: unexpected.join(',') });
  if (dailyDups.length) pairGaps.push({ code: 'daily_duplicate_rows', detail: dailyDups.slice(0, 10).join(',') });

  // ---- 接口比值（近月，自 D-26 至 as_of）
  const ratioRes = await fetchChunked('get_future_virtual_ratio', () => ({ symbol: [near] }), windowDays, 'date',
    LIMITS.rpcTries, LIMITS.ratioMaxChunkTradingDays);
  const ratioRows = ratioRes.rows.filter(r => { const d = ndate(r.date); return d && d <= ctx.asOf && String(r.symbol) === near; }).sort(byDateAsc);
  const ratioDates = new Set(ratioRows.map(r => ndate(r.date)));
  const ratioMissing = windowDays.filter(d => !ratioDates.has(d));
  const ratioNull = ratioRows.filter(r => num(r.ratio) === null).map(r => ndate(r.date));
  const ratioUnexpected = uniqueSorted(ratioRes.rows.filter(r => String(r.symbol) !== near).map(r => String(r.symbol)));
  const ratioDups = dupKeys(ratioRows, r => `${r.symbol}|${ndate(r.date)}`);
  const ratioLast = ratioRows.length ? ndate(ratioRows[ratioRows.length - 1].date) : null;
  pair.virtual_ratio = {
    method: 'get_future_virtual_ratio', symbol: near,
    params: { symbol: [near], start_date: windowDays[0] || null, end_date: ctx.asOf, fields: FIELDS.get_future_virtual_ratio },
    requests: ratioRes.requests, errors: ratioRes.errors,
    status: ratioRes.errors.length && !ratioRows.length ? 'error' : !ratioRows.length ? (ratioRes.errors.length ? 'error' : 'empty')
      : (ratioMissing.length || ratioRes.errors.length || ratioNull.length) ? 'partial' : 'ok',
    rows: ratioRows, dates: uniqueSorted([...ratioDates]), missing_days: ratioMissing,
    first_date: ratioRows.length ? ndate(ratioRows[0].date) : null, last_date: ratioLast,
    missing_as_of: !ratioDates.has(ctx.asOf),
    null_ratio_dates: ratioNull, unexpected_symbols: ratioUnexpected, duplicate_keys: ratioDups,
  };
  if (ratioRes.errors.length) pairGaps.push({ code: 'virtual_ratio_fetch_failed', detail: `失败分块 ${ratioRes.errors.length} 个` });
  if (!ratioRows.length) pairGaps.push({ code: 'virtual_ratio_no_rows', detail: `D-26..${ctx.asOf} 无比值数据` });
  else if (!ratioDates.has(ctx.asOf)) pairGaps.push({ code: 'virtual_ratio_missing_as_of', detail: `${ctx.asOf} 比值缺报（最后 ${ratioLast || '无'}）`, last_date: ratioLast });
  if (ratioNull.length) pairGaps.push({ code: 'virtual_ratio_null_values', detail: `${ratioNull.length} 行 ratio 为空/非数值: ${ratioNull.slice(0, 10).join(',')}` });

  // ---- 跨期价差核对当日近减远
  const xaParams = { contract_symbol_1: near, contract_symbol_2: far, date: ctx.asOf };
  const xaRes = await apiFetch(cacheName('get_future_calendar_arbitrage', xaParams), 'get_future_calendar_arbitrage', xaParams, 'date', 1);
  const xaRows = xaRes.rows.filter(r => ndate(r.date) === ctx.asOf).sort(byDateAsc);
  const xaRow = xaRows.find(r => String(r.contract_symbol_1) === near && String(r.contract_symbol_2) === far)
    || xaRows[0] || null;
  const xaPairsOk = xaRow ? (String(xaRow.contract_symbol_1) === near && String(xaRow.contract_symbol_2) === far) : null;
  const apiVal = xaRow ? num(xaRow.cross_term_arbitrage) : null;
  const nearAsOf = nearRows.find(r => ndate(r.date) === ctx.asOf) || null;
  const farAsOf = farRows.find(r => ndate(r.date) === ctx.asOf) || null;
  const s1 = nearAsOf ? num(nearAsOf.settlement) : null;
  const s2 = farAsOf ? num(farAsOf.settlement) : null;
  const settDiff = (s1 !== null && s2 !== null) ? s1 - s2 : null;
  const absDelta = (apiVal !== null && settDiff !== null) ? Math.abs(apiVal - settDiff) : null;
  pair.calendar_arbitrage = {
    method: 'get_future_calendar_arbitrage', date: ctx.asOf,
    params: xaParams,
    requests: [{ date: ctx.asOf, ok: xaRes.ok, row_count: xaRes.ok ? xaRes.rows.length : 0, ...(xaRes.ok ? {} : { error: xaRes.error }) }],
    status: !xaRes.ok ? 'error' : !xaRow ? 'empty' : apiVal === null ? 'partial' : 'ok',
    error: xaRes.ok ? null : xaRes.error,
    rows: xaRes.rows.filter(r => { const d = ndate(r.date); return d && d <= ctx.asOf; }),
    value: apiVal,
    contract_pairs_match: xaPairsOk,
    cross_check: {
      near_settlement: s1, far_settlement: s2, near_minus_far_settlement: settDiff,
      api_cross_term_arbitrage: apiVal, abs_diff_vs_settlement: absDelta,
      match: absDelta === null ? null : absDelta <= LIMITS.xarbTolerance,
      tolerance: LIMITS.xarbTolerance,
      note: 'api 口径为 settlement_1 - settlement_2（当日近减远）；与日线结算价差对照，不作为交易判断',
    },
  };
  if (!xaRes.ok) pairGaps.push({ code: 'calendar_arbitrage_unavailable', detail: `接口未返回 ${ctx.asOf} 跨期价差：${xaRes.error ? xaRes.error.message : 'unknown'}` });
  else if (!xaRow) pairGaps.push({ code: 'calendar_arbitrage_missing', detail: `${ctx.asOf} 无跨期价差行` });
  else if (apiVal === null) pairGaps.push({ code: 'calendar_arbitrage_null', detail: `${ctx.asOf} cross_term_arbitrage 为空/非数值` });
  else if (absDelta !== null && absDelta > LIMITS.xarbTolerance) {
    pairGaps.push({ code: 'calendar_arbitrage_mismatch', detail: `api=${apiVal} 与日线近减远=${settDiff} 相差 ${absDelta}` });
  }

  pair.gaps = pairGaps.map(g => ({ scope: `${code}/${near}`, ...g }));
  return pair;
}

// ---------------------------------------------------------------- 品种级序列（仓单/库存）
function seriesBlock({ method, params, res, code, valueField, expectedDays, asOf, resultOk, periodic = false, idxOf = null, idxT = null }) {
  const block = {
    method, params, requested_end: asOf,
    periodic_series: periodic,
    missing_days_applicable: !periodic,
    days_expected: expectedDays.length,
    range: expectedDays.length ? { start: expectedDays[0], end: expectedDays[expectedDays.length - 1] } : null,
    status: 'error', rows: [], dates: [], missing_days: [], zero_dates: [],
    first_date: null, last_date: null, last_date_lt_as_of: null,
    null_value_dates: [], duplicate_dates: [], rows_beyond_as_of: 0, rows_bad_date: 0,
    error: null, errors: [],
  };
  if (!resultOk) {
    block.error = res.error || { name: 'Error', code: null, message: 'request failed' };
    block.errors = [block.error];
    return block;
  }
  const codeRows = res.rows.filter(r => String(r.underlying_symbol) === code);
  const badDate = codeRows.filter(r => !ndate(r.date));
  const beyond = codeRows.filter(r => { const d = ndate(r.date); return d && d > asOf; });
  const rows = codeRows.filter(r => { const d = ndate(r.date); return d && d <= asOf; }).sort(byDateAsc);
  const dates = uniqueSorted(rows.map(r => ndate(r.date)));
  // 日频序列（仓单）逐交易日核对缺报；周期序列（库存多为周频）不把"两次发布之间"当缺报，只给观察间隔与滞后
  const missing = periodic ? [] : expectedDays.filter(d => !dates.includes(d));
  block.rows = rows;
  block.dates = dates;
  block.missing_days = missing;
  block.duplicate_dates = dupKeys(rows, r => ndate(r.date));
  block.zero_dates = uniqueSorted(rows.filter(r => num(r[valueField]) === 0).map(r => ndate(r.date)));
  block.null_value_dates = rows.filter(r => num(r[valueField]) === null).map(r => ndate(r.date));
  block.rows_bad_date = badDate.length;
  block.rows_beyond_as_of = beyond.length;
  block.first_date = dates[0] || null;
  block.last_date = dates[dates.length - 1] || null;
  block.last_date_lt_as_of = block.last_date ? block.last_date < asOf : null;
  if (periodic) {
    const idxs = dates.map(d => (idxOf ? idxOf.get(d) : null)).filter(i => i != null);
    const intervals = [];
    for (let i = 1; i < idxs.length; i++) intervals.push(idxs[i] - idxs[i - 1]);
    block.obs_count = rows.length;
    block.obs_interval_trading_days = intervals;
    block.max_obs_interval_trading_days = intervals.length ? Math.max(...intervals) : null;
    block.trading_days_since_last_obs = (idxT != null && idxs.length) ? idxT - idxs[idxs.length - 1] : null;
    const staleLimit = LIMITS.inventoryStaleTradingDays;
    block.status = !rows.length ? 'empty'
      : (block.null_value_dates.length || block.duplicate_dates.length || block.trading_days_since_last_obs > staleLimit) ? 'partial' : 'ok';
  } else {
    block.status = !rows.length ? 'empty' : (missing.length || block.null_value_dates.length || block.duplicate_dates.length) ? 'partial' : 'ok';
  }
  return block;
}

async function fetchProductSeries(codeList, asOf, tds, idxT) {
  const wrFrom = Math.max(0, idxT - LIMITS.receiptLookbackTradingDays + 1);
  const invFrom = Math.max(0, idxT - LIMITS.inventoryLookbackTradingDays + 1);
  const wrStart = tds[wrFrom];
  const invStart = tds[invFrom];
  const expectedWr = tds.slice(wrFrom, idxT + 1);
  const expectedInv = tds.slice(invFrom, idxT + 1);

  const wrParams = { underlying_symbol: codeList, start_date: wrStart, end_date: asOf, fields: FIELDS.get_future_warehouse_receipt };
  let wr = await apiFetch(cacheName('get_future_warehouse_receipt', wrParams), 'get_future_warehouse_receipt', wrParams, 'date', LIMITS.rpcTries);
  const wrPerCode = new Map();
  if (wr.ok) { for (const c of codeList) wrPerCode.set(c, { ok: true, rows: wr.rows, error: null, params: wrParams, batch: true }); }
  else {
    for (const c of codeList) {
      const p = { underlying_symbol: c, start_date: wrStart, end_date: asOf, fields: FIELDS.get_future_warehouse_receipt };
      const r = await apiFetch(cacheName('get_future_warehouse_receipt', p), 'get_future_warehouse_receipt', p, 'date', LIMITS.rpcTries);
      wrPerCode.set(c, { ok: r.ok, rows: r.ok ? r.rows : [], error: r.ok ? null : r.error, params: p, batch: false });
    }
  }

  const invParams = { symbol: codeList, start_date: invStart, end_date: asOf };
  let inv = await apiFetch(cacheName('get_future_inventory', invParams), 'get_future_inventory', invParams, 'date', LIMITS.rpcTries);
  const invPerCode = new Map();
  if (inv.ok) { for (const c of codeList) invPerCode.set(c, { ok: true, rows: inv.rows, error: null, params: invParams, batch: true }); }
  else {
    for (const c of codeList) {
      const p = { symbol: c, start_date: invStart, end_date: asOf };
      const r = await apiFetch(cacheName('get_future_inventory', p), 'get_future_inventory', p, 'date', LIMITS.rpcTries);
      invPerCode.set(c, { ok: r.ok, rows: r.ok ? r.rows : [], error: r.ok ? null : r.error, params: p, batch: false });
    }
  }
  return { wrPerCode, invPerCode, expectedWr, expectedInv, wrStart, invStart, wrBatchOk: wr.ok, invBatchOk: inv.ok };
}

// ---------------------------------------------------------------- 主流程
/** --out 必须是新文件：已存在则拒绝覆盖；也不允许写进技能包目录（包内只读）。 */
function assertOutPath(out) {
  const abs = path.resolve(out);
  if (fs.existsSync(abs)) throw new Error(`--out 已存在，拒绝覆盖: ${abs}（请换新文件或新目录）`);
  const rel = path.relative(PKG_ROOT, abs);
  if (rel && !rel.startsWith('..') && !path.isAbsolute(rel)) throw new Error(`--out 不允许写进技能包目录: ${abs}`);
  return abs;
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  if (args.help) { process.stdout.write(usage() + '\n'); return 0; }
  if (!args.out) throw new Error(`缺少 --out\n${usage()}`);
  const explicitDate = Boolean(args.date);
  assertOutPath(args.out); // 早失败：不覆盖已有文件、不写进技能包目录
  const asOf = explicitDate ? args.date : shanghaiToday();
  if (!isDate8(asOf)) throw new Error(`--date 需为 YYYYMMDD 合法日期: ${asOf}`);

  const products = (args.products || PRODUCTS).map(p => String(p).toUpperCase());
  for (const p of products) if (!SPEC[p]) throw new Error(`--product 仅支持 CU/M/RB: ${p}`);
  const scanProducts = PRODUCTS.filter(p => products.includes(p));

  const contractsByProduct = {};
  for (const raw of args.contracts) {
    const core = String(raw).trim().toUpperCase().split('.')[0];
    const m = /^([A-Z]+)(\d{4})$/.exec(core);
    if (!m) throw new Error(`--contract 格式应为 品种+YYMM（如 M2701）: ${raw}`);
    const [, prod, yymm] = m;
    if (!SPEC[prod]) throw new Error(`--contract 品种不受支持: ${raw}`);
    if (!scanProducts.includes(prod)) throw new Error(`--contract ${raw} 的品种 ${prod} 不在 --product 列表中`);
    (contractsByProduct[prod] = contractsByProduct[prod] || []).push({ raw, yymm });
  }

  const client = await initClient();
  const doc = {
    schema: SCHEMA,
    generated_at: new Date().toISOString(),
    timezone: TZ,
    request: {
      date: args.date, date_source: explicitDate ? 'explicit' : 'shanghai_today',
      products: scanProducts, contracts: args.contracts, out: args.out,
      client: { baseUrl: client.baseUrl, client_source: client.clientFrom, transport: client.transport, rpc: 'pandaMcp/databaseFetch+databaseQuery' },
    },
    rules: RULES,
    limits: LIMITS,
    as_of: null,
    calendar: null,
    source_summary: {},
    products: {},
    gaps: [],
    errors: [],
  };

  const calendar = await loadCalendar(asOf);
  const tds = calendar.trading_days;
  if (!tds.length) {
    doc.errors.push({ scope: 'calendar', code: 'no_trading_days', detail: '交易日历为空，无法确定 W25/D' });
  }
  const idxOf = new Map(tds.map((d, i) => [d, i]));
  const calMap = new Map(calendar.rows.map(r => [r.nature_date, r.is_trade]));
  const calKnown = calMap.has(asOf);
  const isTd = calKnown && calMap.get(asOf) === 1;
  let lastTd = null;
  for (const d of tds) if (d <= asOf) lastTd = d;
  const idxT = isTd ? idxOf.get(asOf) : null;
  const refIdx = idxT != null ? idxT : (lastTd ? idxOf.get(lastTd) : null);
  const monthChecks = calendar.month_by_key;

  const calendarGaps = [];
  if (!calKnown) {
    calendarGaps.push({ scope: 'calendar', code: 'as_of_missing_from_calendar', detail: `交易日历无 ${asOf}；日历覆盖 ${calendar.range ? calendar.range.start + '..' + calendar.range.end : '无'}`, last_date: lastTd });
  } else if (!isTd) {
    calendarGaps.push({ scope: 'calendar', code: 'as_of_not_trading_day', detail: `${asOf} 为非交易日（休市），不做日期替换、不评估合约对；最后交易日 ${lastTd || '无'}`, last_date: lastTd });
  }
  for (const b of calendar.blocks) {
    if (!b.ok && !b.skipped) calendarGaps.push({ scope: 'calendar', code: 'calendar_block_failed', detail: `${b.tag} ${b.start}..${b.end}: ${b.error ? b.error.message : 'unknown'}` });
  }
  for (const m of calendar.months) {
    if (!m.complete) calendarGaps.push({ scope: 'calendar', code: 'calendar_month_incomplete', detail: `${m.month} 缺 ${m.missing.length} 个自然日（共 ${m.natural_days} 日）` });
  }

  doc.calendar = {
    exchange: calendar.exchange,
    params_template: calendar.params_template,
    date_column: calendar.date_column,
    range: calendar.range,
    trading_days: tds,
    trading_day_count: tds.length,
    months: calendar.months,
    blocks: calendar.blocks,
    rows: calendar.rows,
    conflicts: calendar.conflicts,
    invalid_rows: calendar.invalid_rows,
    errors: calendar.errors,
    month_check_scope: '完整核验 as_of 所在月及其后各月（D 所在月必须 complete 才能确定 D）',
  };

  doc.as_of = {
    date: asOf,
    date_source: explicitDate ? 'explicit' : 'shanghai_today',
    timezone: TZ,
    calendar_known: calKnown,
    is_trading_day: isTd,
    latest_trading_day: lastTd,
    data_rows_kept: 'date <= as_of',
    note: explicitDate
      ? '显式日期：不替换为其他日期；若休市或数据未更新，见 gaps 与各源 last_date'
      : '默认上海当日',
  };

  const ctx = {
    asOf, isTd, calKnown, tds, idxOf, idxT, refIdx, monthChecks,
    month0: asOf.slice(0, 6), gaps: [],
  };

  doc.gaps.push(...calendarGaps);

  // 1) 配对
  const pending = [];
  for (const code of scanProducts) {
    const req = contractsByProduct[code] || [];
    let cands = evaluateCandidates(code, ctx);
    cands = applyContractFilter(code, cands, req);
    const inWindow = cands.filter(c => c.in_window);
    pending.push({ code, cands, selected: inWindow, requested: req, hasContractFilter: req.length > 0 });
  }

  const active = pending.filter(p => p.selected.length);

  // 2) 品种级序列（仅对存在当日窗内合约对的品种拉取）
  let series = null;
  if (active.length && idxT != null) {
    series = await fetchProductSeries(active.map(p => p.code), asOf, tds, idxT);
  }

  // 3) 逐对采集
  for (const p of pending) {
    const code = p.code;
    const prod = {
      product: code, exchange_suffix: SPEC[code].suffix, delivery_cycle: SPEC[code].cycle,
      as_of_trading_day: isTd,
      request_contract_filter: p.hasContractFilter ? p.requested.map(r => r.raw) : null,
      selected_pair_count: p.selected.length,
      pairs: [],
      candidates: p.cands.map(c => ({
        delivery_month: c.delivery_month, delivery: c.delivery, yymm: c.yymm, near: c.near, far: c.far,
        D: c.D, W25: c.W25, offset_td: c.offset_td, offset_ref_td: c.offset_ref_td,
        in_window: c.in_window, phase: c.phase, status: c.status, reason: c.reason,
      })),
      uncovered_reason: null,
      uncovered_detail: null,
      warehouse_receipt: null,
      inventory: null,
      lookback: null,
      gaps: [],
    };

    if (!p.selected.length) {
      const candList = p.cands.map(c => `${c.near}${c.D ? ` D=${c.D} offset_td=${c.offset_td}` : ''} status=${c.status}${c.reason ? ` reason=${c.reason}` : ''}`).join(' | ');
      let reason, detail;
      if (!calKnown) { reason = 'as_of_missing_from_calendar'; detail = `交易日历无 ${asOf}；候选：${candList}`; }
      else if (!isTd) { reason = 'as_of_not_trading_day'; detail = `${asOf} 休市，不做日期替换；候选：${candList}`; }
      else if (p.requested.length) { reason = 'requested_contract_not_in_window'; detail = `限定近月 ${p.requested.map(r => r.raw).join(',')} 不在 [D-25,D]，不替换为其他合约；${candList}`; }
      else if (p.cands.length && p.cands.every(c => c.status === 'unresolved')) { reason = 'calendar_unavailable_for_D_month'; detail = `无法确定候选 D（日历缺口）：${candList}`; }
      else { reason = 'no_pair_in_window'; detail = `当日无处于 [D-25,D] 的标准合约对（未评估即不视为安全）：${candList || '无候选合约'}`; }
      prod.uncovered_reason = reason;
      prod.uncovered_detail = detail;
      prod.gaps.push({ scope: code, code: 'uncovered:' + reason, detail });
    }

    if (p.selected.length && series) {
      const per = active.find(a => a.code === code);
      const wrRes = series.wrPerCode.get(code);
      const invRes = series.invPerCode.get(code);
      prod.warehouse_receipt = seriesBlock({
        method: 'get_future_warehouse_receipt', params: wrRes.params, res: wrRes, code,
        valueField: 'wr_lot_quantity', expectedDays: series.expectedWr, asOf, resultOk: wrRes.ok,
      });
      prod.warehouse_receipt.batch_with = wrRes.batch ? active.map(a => a.code) : null;
      prod.inventory = seriesBlock({
        method: 'get_future_inventory', params: invRes.params, res: invRes, code,
        valueField: 'inventory_qty', expectedDays: series.expectedInv, asOf, resultOk: invRes.ok,
        periodic: true, idxOf, idxT,
      });
      prod.inventory.batch_with = invRes.batch ? active.map(a => a.code) : null;
      const cut = tds[Math.max(0, idxT - 5)];
      prod.inventory.context = {
        cut_td5_of_as_of: cut,
        obs_count_at_or_before_cut: prod.inventory.dates.filter(d => d <= cut).length,
        note: '库存为品种级统计序列（多为周频）；此处只给原行与日期，不做判断',
      };
      prod.lookback = {
        warehouse_receipt: { start: series.wrStart, end: asOf, trading_days: series.expectedWr.length, min_required_trading_days: 90 },
        inventory: { start: series.invStart, end: asOf, trading_days: series.expectedInv.length },
      };
      // 品种级缺口
      const wr = prod.warehouse_receipt, inv = prod.inventory;
      const commonSeriesGaps = (blk, label) => {
        if (blk.status === 'error') {
          prod.gaps.push({ scope: code, code: `${label}_fetch_failed`, detail: blk.error ? blk.error.message : 'unknown' });
          return false;
        }
        if (!blk.rows.length) {
          prod.gaps.push({ scope: code, code: `${label}_no_rows`, detail: `${blk.range ? blk.range.start + '..' + blk.range.end : 'n/a'} 无记录` });
          return false;
        }
        if (blk.null_value_dates.length) prod.gaps.push({ scope: code, code: `${label}_null_values`, detail: `${blk.null_value_dates.length} 行数值为空/非数值`, null_value_dates: blk.null_value_dates });
        if (blk.duplicate_dates.length) prod.gaps.push({ scope: code, code: `${label}_duplicate_dates`, detail: blk.duplicate_dates.slice(0, 10).join(',') });
        return true;
      };
      // 仓单为日频序列：逐交易日核对（缺报日不是 0，报零日列入 zero_dates）
      if (commonSeriesGaps(wr, 'warehouse_receipt')) {
        if (!wr.dates.includes(asOf)) {
          prod.gaps.push({ scope: code, code: 'warehouse_receipt_missing_as_of', detail: `${asOf} 缺报（最后数据日期 ${wr.last_date || '无'}）`, last_date: wr.last_date });
        }
        if (wr.missing_days.length) {
          prod.gaps.push({ scope: code, code: 'warehouse_receipt_missing_days', detail: `回看期 ${wr.days_expected} 个交易日中缺 ${wr.missing_days.length} 日`, missing_days: wr.missing_days });
        }
      }
      // 库存多为周频周期序列：不按日核对；只交代期数、滞后与最新日期
      if (commonSeriesGaps(inv, 'inventory')) {
        if (!inv.dates.includes(asOf)) {
          prod.gaps.push({ scope: code, code: 'inventory_latest_before_as_of', detail: `最新库存统计日 ${inv.last_date || '无'}，距 ${asOf} ${inv.trading_days_since_last_obs} 个交易日（周期序列，非逐日口径）`, last_date: inv.last_date });
        }
        if (inv.trading_days_since_last_obs != null && inv.trading_days_since_last_obs > LIMITS.inventoryStaleTradingDays) {
          prod.gaps.push({ scope: code, code: 'inventory_stale', detail: `最新库存统计日 ${inv.last_date} 距 ${asOf} 已 ${inv.trading_days_since_last_obs} 个交易日（>${LIMITS.inventoryStaleTradingDays}）`, last_date: inv.last_date });
        }
        if (prod.inventory.context.obs_count_at_or_before_cut < 2) {
          prod.gaps.push({ scope: code, code: 'inventory_less_than_two_periods', detail: `${cut} 及之前仅 ${prod.inventory.context.obs_count_at_or_before_cut} 期库存观察` });
        }
      }
    }

    for (const cand of p.selected) {
      const pair = await collectPair(code, cand, ctx);
      prod.pairs.push(pair);
      prod.gaps.push(...pair.gaps);
    }

    doc.products[code] = prod;
    doc.gaps.push(...prod.gaps);
  }

  doc.source_summary = Object.fromEntries(tracker);
  // 只为选中的品种写入 gaps；未被选中的产品不拉数（避免无谓请求与噪声）

  const outPath = path.resolve(args.out);
  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  const tmp = `${outPath}.tmp-${process.pid}`;
  fs.writeFileSync(tmp, JSON.stringify(doc));
  fs.renameSync(tmp, outPath);


  const summary = {
    ok: true, schema: SCHEMA, out: outPath, bytes: fs.statSync(outPath).size,
    as_of: { date: asOf, date_source: explicitDate ? 'explicit' : 'shanghai_today', calendar_known: calKnown, is_trading_day: isTd, latest_trading_day: lastTd },
    calendar: {
      trading_days: tds.length,
      range: calendar.range,
      incomplete_months: calendar.months.filter(m => !m.complete).map(m => m.month),
      blocks_ok: calendar.blocks.filter(b => b.ok).length, blocks_failed: calendar.blocks.filter(b => !b.ok && !b.skipped).length,
    },
    products: Object.fromEntries(Object.entries(doc.products).map(([c, v]) => [c, {
      pairs: v.pairs.map(x => ({
        near: x.near, far: x.far, D: x.D, W25: x.W25, offset_td: x.offset_td, phase: x.phase,
        daily: { status: x.daily.status, rows: x.daily.rows.length, near_last: x.daily.by_symbol[x.near].last_date, far_last: x.daily.by_symbol[x.far].last_date },
        virtual_ratio: { status: x.virtual_ratio.status, rows: x.virtual_ratio.rows.length, last: x.virtual_ratio.last_date },
        calendar_arbitrage: { status: x.calendar_arbitrage.status, value: x.calendar_arbitrage.value, match: x.calendar_arbitrage.cross_check.match },
        gap_codes: x.gaps.map(g => g.code),
      })),
      uncovered_reason: v.uncovered_reason,
      warehouse_receipt: v.warehouse_receipt ? { status: v.warehouse_receipt.status, rows: v.warehouse_receipt.rows.length, first: v.warehouse_receipt.first_date, last: v.warehouse_receipt.last_date, missing_days: v.warehouse_receipt.missing_days.length, zero_dates: v.warehouse_receipt.zero_dates.length } : null,
      inventory: v.inventory ? { status: v.inventory.status, rows: v.inventory.rows.length, first: v.inventory.first_date, last: v.inventory.last_date, obs_interval_td: v.inventory.max_obs_interval_trading_days, td_since_last: v.inventory.trading_days_since_last_obs, cut_obs: v.inventory.context ? v.inventory.context.obs_count_at_or_before_cut : null } : null,
      gap_codes: [...new Set(v.gaps.map(g => g.code))],
    }])),
    sources: Object.fromEntries(Object.entries(doc.source_summary).map(([m, s]) => [m, { calls: s.calls, ok: s.ok_calls, failed: s.failed_calls, rows: s.rows, first: s.first_date, last: s.last_date }])),
    gap_total: doc.gaps.length,
    gap_codes: Object.entries(doc.gaps.reduce((acc, g) => { acc[g.code] = (acc[g.code] || 0) + 1; return acc; }, {})),
  };
  process.stdout.write(JSON.stringify(summary) + '\n');
  return 0;
}

main().then(code => { process.exitCode = code || 0; }).catch(err => {
  process.stderr.write(JSON.stringify({ ok: false, error: safeError(err), usage: usage() }) + '\n');
  process.exitCode = 1;
});
