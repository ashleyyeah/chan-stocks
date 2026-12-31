/**
 * 100% browser-local CSV parsing for brokerage exports (Fidelity / Schwab /
 * Vanguard / E*TRADE style): Positions tables and RSU vest / tax-lot tables.
 *
 * STRICT PRIVACY CONTRACT: this module is pure TypeScript — it never imports
 * fetch/XHR, never touches the network, and never uploads anything. CSV text
 * handed to these functions is parsed strictly inside the browser; the
 * resulting numbers go straight into `localStorage` via the caller. No personal
 * number or CSV byte may ever leave the device through this module.
 */

// ---------- RFC-4180 row parser ----------

/**
 * Parse CSV text into an array of field arrays.
 * - Strips a leading UTF-8 BOM (`\uFEFF`).
 * - Handles CRLF and LF line endings (and lone-CR legacy files).
 * - Supports double-quoted fields containing commas, newlines, and `""`
 *   escaped quotes.
 * - Skips completely empty (or whitespace-only) lines.
 */
export function parseCsvRows(text: string): string[][] {
  const src = text.charCodeAt(0) === 0xfeff ? text.slice(1) : text;
  const rows: string[][] = [];
  let row: string[] = [];
  let field = "";
  let inQuotes = false;
  let fieldStarted = false;
  let rowHasContent = false;

  const endField = () => {
    row.push(field);
    if (field.trim() !== "") rowHasContent = true;
    field = "";
    fieldStarted = false;
  };
  const endRow = () => {
    endField();
    // Only skip truly empty lines; keep rows that carry any content.
    if (rowHasContent) rows.push(row);
    row = [];
    rowHasContent = false;
  };

  for (let i = 0; i < src.length; i += 1) {
    const ch = src[i];
    if (inQuotes) {
      if (ch === '"') {
        if (src[i + 1] === '"') {
          field += '"';
          i += 1; // escaped quote ""
        } else {
          inQuotes = false;
        }
      } else {
        field += ch;
      }
      continue;
    }
    if (ch === '"' && !fieldStarted) {
      inQuotes = true;
      fieldStarted = true;
      continue;
    }
    if (ch === '"') {
      // Stray quote inside an unquoted field: keep it literally.
      field += ch;
      fieldStarted = true;
      continue;
    }
    if (ch === ",") {
      endField();
      continue;
    }
    if (ch === "\r") {
      if (src[i + 1] === "\n") continue; // \r\n — the \n ends the row
      endRow(); // lone CR (legacy Mac line ending)
      continue;
    }
    if (ch === "\n") {
      endRow();
      continue;
    }
    field += ch;
    fieldStarted = true;
  }
  // Flush a final row that has no trailing newline.
  if (fieldStarted || field !== "" || row.length > 0) endRow();
  return rows;
}

// ---------- scalar helpers ----------

/**
 * Parse a money-ish cell: strips `$`, `,`, and whitespace, converts accounting
 * parentheses `($123.45)` → `-123.45`, and returns `null` for non-numeric
 * input (empty cells, text, dashes).
 */
export function parseMoney(raw: string): number | null {
  if (raw == null) return null;
  let s = String(raw).trim();
  if (!s) return null;
  let negative = false;
  const paren = /^\((.*)\)$/.exec(s);
  if (paren) {
    negative = true;
    s = paren[1].trim();
  }
  s = s.replace(/[$,\s]/g, "");
  if (!/^[+-]?(\d+(\.\d+)?|\.\d+)$/.test(s)) return null;
  const n = Number(s);
  if (!Number.isFinite(n)) return null;
  return negative ? -n : n;
}

const MONTH_NAMES: Record<string, number> = {
  jan: 1, january: 1,
  feb: 2, february: 2,
  mar: 3, march: 3,
  apr: 4, april: 4,
  may: 5,
  jun: 6, june: 6,
  jul: 7, july: 7,
  aug: 8, august: 8,
  sep: 9, sept: 9, september: 9,
  oct: 10, october: 10,
  nov: 11, november: 11,
  dec: 12, december: 12,
};

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

/** Validate a calendar date and render it as "YYYY-MM-DD", else null. */
function toIsoOrNull(year: number, month: number, day: number): string | null {
  if (
    !Number.isFinite(year) ||
    !Number.isFinite(month) ||
    !Number.isFinite(day) ||
    year < 1900 ||
    year > 2200
  ) {
    return null;
  }
  const dt = new Date(year, month - 1, day);
  if (
    dt.getFullYear() !== year ||
    dt.getMonth() !== month - 1 ||
    dt.getDate() !== day
  ) {
    return null;
  }
  return `${year}-${pad2(month)}-${pad2(day)}`;
}

/**
 * Parse the date formats brokers actually emit into "YYYY-MM-DD":
 * `YYYY-MM-DD`, `MM/DD/YYYY`, `M/D/YYYY`, `MM-DD-YYYY`, and month-name forms
 * like `Mon DD, YYYY` / `MMM DD YYYY` / `Month DD, YYYY`. Returns null when
 * the cell is not a recognizable date.
 */
export function parseIsoDateFlexible(raw: string): string | null {
  if (raw == null) return null;
  const s = String(raw).trim();
  if (!s) return null;

  let m: RegExpExecArray | null;
  // ISO-ish: YYYY-MM-DD or YYYY/MM/DD
  if ((m = /^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$/.exec(s))) {
    return toIsoOrNull(Number(m[1]), Number(m[2]), Number(m[3]));
  }
  // US order: MM/DD/YYYY, M/D/YYYY, MM-DD-YYYY
  if ((m = /^(\d{1,2})[-/](\d{1,2})[-/](\d{4})$/.exec(s))) {
    return toIsoOrNull(Number(m[3]), Number(m[1]), Number(m[2]));
  }
  // Month-name forms: "Jan 15, 2024" / "January 15 2024" / "Sep 3rd, 2025"
  if ((m = /^([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})$/.exec(s))) {
    const month = MONTH_NAMES[m[1].toLowerCase()];
    if (month != null) return toIsoOrNull(Number(m[3]), month, Number(m[2]));
  }
  return null;
}

// ---------- header detection helpers ----------

/** Lowercase and strip everything except a-z0-9 ("Cost Basis/Share" → "costbasisshare"). */
function normKey(s: string): string {
  return String(s ?? "").toLowerCase().replace(/[^a-z0-9]/g, "");
}

/** First column whose normalized header contains any key (keys checked in priority order). */
function findColumn(header: string[], keys: string[]): number {
  for (const key of keys) {
    for (let i = 0; i < header.length; i += 1) {
      if (header[i].includes(key)) return i;
    }
  }
  return -1;
}

/** Same as findColumn but never returns an already-assigned column index. */
function findFreeColumn(
  header: string[],
  keys: string[],
  taken: ReadonlySet<number>,
): number {
  for (const key of keys) {
    for (let i = 0; i < header.length; i += 1) {
      if (taken.has(i)) continue;
      if (header[i].includes(key)) return i;
    }
  }
  return -1;
}

// ---------- Brokerage Positions importer ----------

export type ParsedTaxType = "roth" | "traditional" | "taxable";

export interface ParsedPositionAccount {
  /** Account name cell (or "Imported Brokerage" when the CSV has none). */
  name: string;
  taxType: ParsedTaxType;
  /** Broad ETFs / stocks, in raw CSV dollars. */
  equity: number;
  /** Cash / T-Bills / Money Market, in raw CSV dollars. */
  cash: number;
  /** Company single-stock RSU value, in raw CSV dollars. */
  rsu: number;
}

export interface PositionsParseResult {
  accounts: ParsedPositionAccount[];
  /** Number of data rows scanned below the header row. */
  rowCount: number;
  warning?: string;
}

/** Money-market / T-Bill / cash-like instruments seen across US brokers. */
const CASH_TICKER_EXACT = new Set([
  "SGOV", "BIL", "USFR", "VBIL", "TFLO", "SHV", "SPAXX", "FDRXX", "FCASH",
  "VUSXX", "VMFXX", "SWVXX", "SPRXX", "CORE", "CASH", "PENDING",
]);

const CASH_PHRASE_RE = /(?:\bCASH\b|MONEY\s*MARKET|TREASURY|T-?\s*BILL|US\s*TREAS)/;

function isCashLike(symbol: string, description: string): boolean {
  const sym = symbol.trim().toUpperCase();
  if (CASH_TICKER_EXACT.has(sym)) return true;
  if (sym.startsWith("91279")) return true; // US T-Bill CUSIP prefix
  return CASH_PHRASE_RE.test(`${sym} ${description}`.toUpperCase());
}

/** Infer the tax bucket from the account name (roth → roth, 401k/ira → traditional). */
export function inferTaxTypeFromAccountName(accountName: string): ParsedTaxType {
  const n = accountName.toLowerCase();
  if (n.includes("roth")) return "roth";
  if (
    n.includes("401k") ||
    n.includes("401(k)") ||
    n.includes("traditional") ||
    n.includes("rollover") ||
    n.includes("ira")
  ) {
    return "traditional";
  }
  return "taxable";
}

const round2 = (x: number): number => Math.round(x * 100) / 100;

/**
 * Parse a brokerage Positions export (Fidelity / Schwab / Vanguard / E*TRADE).
 * Scans the first 15 rows for a header containing a symbol column and a value
 * column, then aggregates every row with a valid positive value by account
 * name into equity / cash / RSU buckets. Pure & synchronous — the CSV never
 * leaves the browser.
 */
export function parsePositionsCsv(
  text: string,
  rsuSymbol?: string,
): PositionsParseResult {
  const rows = parseCsvRows(text);
  if (rows.length === 0) {
    return { accounts: [], rowCount: 0, warning: "The CSV file appears to be empty." };
  }

  // ----- locate the header row within the first 15 rows -----
  let headerIdx = -1;
  let symCol = -1;
  let valCol = -1;
  let acctCol = -1;
  let descCol = -1;
  const scanLimit = Math.min(rows.length, 15);
  for (let i = 0; i < scanLimit; i += 1) {
    const header = rows[i].map(normKey);
    const sym = findColumn(header, ["symbol", "ticker"]);
    const val = findColumn(header, [
      "currentvalue", "marketvalue", "totalvalue", "value", "endingvalue", "balance",
    ]);
    if (sym < 0 || val < 0) continue;
    headerIdx = i;
    symCol = sym;
    valCol = val;
    const taken = new Set<number>([sym, val]);
    acctCol = findFreeColumn(header, ["accountname", "accountnumber", "account"], taken);
    if (acctCol >= 0) taken.add(acctCol);
    descCol = findFreeColumn(
      header,
      ["description", "securitydescription", "security", "holdings", "name"],
      taken,
    );
    break;
  }

  if (headerIdx < 0) {
    return {
      accounts: [],
      rowCount: 0,
      warning:
        "Couldn't recognize the columns — expected a Symbol/Ticker column plus a Current/Market/Total Value column.",
    };
  }

  // ----- aggregate data rows by account name -----
  const rsuKey = (rsuSymbol ?? "").trim().toUpperCase();
  const byAccount = new Map<
    string,
    { equity: number; cash: number; rsu: number }
  >();
  let rowCount = 0;

  for (let i = headerIdx + 1; i < rows.length; i += 1) {
    const cells = rows[i];
    if (cells.every((c) => String(c ?? "").trim() === "")) continue;
    rowCount += 1;

    const symbol = String(cells[symCol] ?? "").trim();
    const description = descCol >= 0 ? String(cells[descCol] ?? "").trim() : "";
    const value = parseMoney(String(cells[valCol] ?? ""));
    if (value == null || value <= 0) continue; // subtotal / zero / unpriced rows

    let bucket: "equity" | "cash" | "rsu";
    const symUp = symbol.toUpperCase();
    if (isCashLike(symbol, description)) {
      bucket = "cash";
    } else if (rsuKey !== "" && symUp === rsuKey) {
      bucket = "rsu";
    } else {
      bucket = "equity";
    }

    let name =
      acctCol >= 0 ? String(cells[acctCol] ?? "").trim() : "Imported Brokerage";
    if (!name) name = "Imported Brokerage";

    const agg = byAccount.get(name) ?? { equity: 0, cash: 0, rsu: 0 };
    agg[bucket] += value;
    byAccount.set(name, agg);
  }

  const accounts: ParsedPositionAccount[] = Array.from(byAccount.entries()).map(
    ([name, agg]) => ({
      name,
      taxType: inferTaxTypeFromAccountName(name),
      equity: round2(agg.equity),
      cash: round2(agg.cash),
      rsu: round2(agg.rsu),
    }),
  );

  if (accounts.length === 0) {
    return {
      accounts: [],
      rowCount,
      warning: "No rows with a positive value were found in this CSV.",
    };
  }
  return { accounts, rowCount };
}

// ---------- RSU tax-lot importer ----------

export interface ParsedRsuLot {
  /** "YYYY-MM-DD". */
  vestDate: string;
  shares: number;
  /** Per-share basis (vest price) in dollars. */
  vestPrice: number;
}

export interface RsuLotsParseResult {
  lots: ParsedRsuLot[];
  /** Data rows scanned that did NOT produce a lot. */
  skippedRows: number;
  warning?: string;
}

/**
 * Parse an RSU vest / tax-lot history export. Scans the first 15 rows for a
 * header with a date column, a shares column, and a basis column — either a
 * per-share basis (`cost basis per share` / `unit cost` / `vest price` /
 * `cost/share` / `avg cost`) or a total basis (`cost basis` / `total cost`)
 * which is divided by shares. When `symbolFilter` is given and the CSV has a
 * symbol column, only matching rows are kept. Pure & synchronous.
 */
export function parseRsuLotsCsv(
  text: string,
  symbolFilter?: string,
): RsuLotsParseResult {
  const rows = parseCsvRows(text);
  if (rows.length === 0) {
    return {
      lots: [],
      skippedRows: 0,
      warning: "The CSV file appears to be empty.",
    };
  }

  // ----- locate the header row within the first 15 rows -----
  let headerIdx = -1;
  let dateCol = -1;
  let sharesCol = -1;
  let perShareBasisCol = -1;
  let totalBasisCol = -1;
  let symCol = -1;
  const scanLimit = Math.min(rows.length, 15);
  for (let i = 0; i < scanLimit; i += 1) {
    const header = rows[i].map(normKey);
    const date = findColumn(header, [
      "dateacquired", "acquired", "acquisitiondate", "vestdate",
      "purchasedate", "opendate", "date",
    ]);
    const shares = findColumn(header, ["quantity", "shares", "qty"]);
    // Per-share keys FIRST: "costbasispershare" also contains "costbasis".
    const perShare = findColumn(header, [
      "costbasispershare", "unitcost", "vestprice", "costshare", "costsh",
      "costpershare", "avgcost", "averagecost",
    ]);
    const totalBasis =
      perShare >= 0
        ? -1
        : findColumn(header, ["costbasistotal", "totalcost", "costbasis"]);
    if (date < 0 || shares < 0 || (perShare < 0 && totalBasis < 0)) continue;
    headerIdx = i;
    dateCol = date;
    sharesCol = shares;
    perShareBasisCol = perShare;
    totalBasisCol = totalBasis;
    symCol = findColumn(header, ["symbol", "ticker"]);
    break;
  }

  if (headerIdx < 0) {
    return {
      lots: [],
      skippedRows: 0,
      warning:
        "Couldn't recognize the columns — expected a date, shares/quantity, and a cost-basis or vest-price column.",
    };
  }

  const filterKey = (symbolFilter ?? "").trim().toUpperCase();

  // ----- parse valid lot rows -----
  const lots: ParsedRsuLot[] = [];
  let rowCount = 0;
  for (let i = headerIdx + 1; i < rows.length; i += 1) {
    const cells = rows[i];
    if (cells.every((c) => String(c ?? "").trim() === "")) continue;
    rowCount += 1;

    if (filterKey !== "" && symCol >= 0) {
      const sym = String(cells[symCol] ?? "").trim().toUpperCase();
      if (sym !== filterKey) continue; // belongs to a different holding
    }

    const vestDate = parseIsoDateFlexible(String(cells[dateCol] ?? ""));
    if (!vestDate) continue;
    const shares = parseMoney(String(cells[sharesCol] ?? ""));
    if (shares == null || shares <= 0) continue;

    let vestPrice: number | null;
    if (perShareBasisCol >= 0) {
      vestPrice = parseMoney(String(cells[perShareBasisCol] ?? ""));
    } else {
      const total = parseMoney(String(cells[totalBasisCol] ?? ""));
      vestPrice = total != null && total > 0 ? total / shares : null;
    }
    if (vestPrice == null || vestPrice <= 0) continue;

    lots.push({ vestDate, shares, vestPrice: round2(vestPrice) });
  }

  if (lots.length === 0) {
    return {
      lots: [],
      skippedRows: rowCount,
      warning:
        "No valid vest rows found — each lot needs a date, shares > 0, and a positive price/basis.",
    };
  }
  return { lots, skippedRows: rowCount - lots.length };
}