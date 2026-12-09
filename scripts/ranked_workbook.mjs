import fs from "node:fs/promises";
import { createRequire } from "node:module";
import path from "node:path";
import { pathToFileURL } from "node:url";

// The desktop launcher provides the bundled Node executable for each run.
const runtime = path.resolve(path.dirname(process.execPath), "..");
const require = createRequire(path.join(runtime, "goldtrend-report.cjs"));
const { Workbook, SpreadsheetFile } = await import(pathToFileURL(require.resolve("@oai/artifact-tool")).href);
const [output, previewDir] = process.argv.slice(2);
const input = [];
for await (const chunk of process.stdin) input.push(chunk);
const data = JSON.parse(Buffer.concat(input).toString("utf8"));

const book = Workbook.create();
const overview = book.worksheets.add("模拟盘总览");
const ranked = book.worksheets.add("历史排名");
const equity = book.worksheets.add("每日净值");
const detail = book.worksheets.add("指标口径");
const font = "Microsoft YaHei";
const dark = "#233B50";
const light = "#CCDCE8";
const colors = [dark, "#336B87", "#A5793F"];
const percentage = "0.00%;(0.00%);0.00%";
const missing = "待积累";
const aliases = { MA15_60_WEEKLY12: "15/60 周更", MA15_60: "15/60", MA20_60_VOL15: "20/60 波控" };
const metricKeys = ["cagr", "drawdown", "sharpe"];
const rows = data.strategies;

function value(sheet, cell, content) {
  sheet.getRange(cell).values = [[content]];
}

function table(sheet, firstRow, headings, values) {
  const header = sheet.getRangeByIndexes(firstRow - 1, 1, 1, headings.length);
  header.values = [headings];
  header.format.fill = "#F2F2F2";
  header.format.font.bold = true;
  header.format.horizontalAlignment = "center";
  header.format.rowHeight = 14;
  const body = sheet.getRangeByIndexes(firstRow, 1, values.length, headings.length);
  body.values = values;
  body.format.rowHeight = 14;
}

function setup(sheet, title, widths, lastCol, endRow) {
  sheet.showGridLines = false;
  const body = sheet.getRange(`A1:${lastCol}${endRow}`);
  body.format.font = { name: font, size: 10, color: dark };
  body.format.verticalAlignment = "center";
  for (const [column, width] of Object.entries(widths)) sheet.getRange(`${column}:${column}`).format.columnWidth = width;
  sheet.getRange("A:A").format.columnWidth = 2.83203125;
  value(sheet, "B2", title);
  value(sheet, "B3", sheet.name);
  const row = sheet.getRange(`B2:${lastCol}2`);
  row.format.font.size = 14;
  row.format.font.bold = true;
  row.format.rowHeight = 23;
  row.format.borders = { bottom: { style: "thin", color: light } };
}

function formatNumbers(sheet, formats) {
  for (const [range, format] of Object.entries(formats)) {
    sheet.getRange(range).setNumberFormat(format);
    sheet.getRange(range).format.horizontalAlignment = "right";
  }
}

function chart(sheet, type, title, from, to, format, series, bounds = {}) {
  const figure = sheet.charts.add(type, {});
  figure.title = title;
  figure.titleTextStyle.fontSize = 12;
  figure.titleTextStyle.typeface = font;
  figure.setPosition(from, to);
  figure.hasLegend = series.length > 1;
  if (figure.hasLegend) figure.legend = { position: "top", textStyle: { typeface: font } };
  figure.apply({
    xAxis: { axisType: "textAxis", majorGridlines: null, minorGridlines: null, textStyle: { typeface: font } },
    yAxis: { ...bounds, numberFormatCode: format, numberFormatSourceLinked: false, textStyle: { typeface: font },
      majorGridlines: { fill: "#F2F2F2", width: 1 } },
  });
  for (const [index, item] of series.entries()) {
    const plot = figure.series.add(item.name);
    plot.categoryFormula = item.categories;
    plot.formula = item.values;
    plot.fill = colors[index];
    if (type === "line") plot.line = { fill: colors[index], style: index === 1 ? "dashed" : "solid", width: 2 };
  }
}

const standard = { B: 11, C: 33, D: 17, E: 15, F: 15, G: 15, H: 15, I: 16, J: 10, K: 11 };
setup(overview, "GoldTrend 518880 加权前三模拟盘", standard, "K", 47);
value(overview, "B5", `账户启动 ${data.initialized.slice(0, 10)}   已结算行情截止 ${data.last_session ?? "待首次收盘"}   收盘记录 ${data.session_count} 日`);
value(overview, "B6", `信号历史行情截止 ${data.last_market_date}   每套账户独立持有 518880，期初虚拟资金 ¥100,000`);
table(overview, 8, ["历史名次", "策略", "综合指数 / 100", "净年化", "夏普比率", "最大回撤", "权益（元）", "成交笔数"],
  rows.map(({ historical }) => [historical.rank, historical.name, null, null, null, null, null, null]));
for (let index = 0; index < rows.length; index++) {
  const row = 9 + index;
  overview.getRange(`D${row}:I${row}`).formulas = [[..."CDEFGH"].map(col => `='指标口径'!${col}${row}`)];
}
formatNumbers(overview, { "D9:D11": "0.00", "E9:E11": percentage, "F9:F11": "0.000", "G9:G11": percentage,
  "H9:H11": "#,##0.00", "I9:I11": "0" });
value(overview, "B13", `净年化与夏普至少需要 ${data.minimum_sessions} 个日收益。无波动时夏普留空，综合指数须三项齐全。`);
if (data.session_count === 0) value(overview, "B14", "等待首个收盘。净值页目前仅列期初资金。");
const equityEnd = 7 + data.records.length;
if (data.session_count > 0) {
  for (const [name, cols, from, to, format] of [
    ["扣除交易成本后的净值", "DEF", "B16", "K30", "0.000"],
    ["自权益峰值回撤", "GHI", "B32", "K46", "0.0%"],
  ]) {
    chart(overview, "line", name, from, to, format, rows.map((row, index) => ({ name: aliases[row.code],
      categories: `'每日净值'!$Q$8:$Q$${equityEnd}`, values: `'每日净值'!$${cols[index]}$8:$${cols[index]}$${equityEnd}` })));
  }
}

setup(ranked, "93 套候选策略加权前三", standard, "K", 43);
value(ranked, "B5", `共同历史验证区间 ${data.historical_window.replace(" to ", " 至 ")}`);
value(ranked, "B6", "分位分按 93 套历史策略计算。净年化 50%、最大回撤 30%、夏普比率 20%。");
table(ranked, 8, ["名次", "策略", "综合指数 / 100", "净年化", "夏普比率", "最大回撤", "ETF", "图例简称"],
  rows.map(({ code, historical: h }) => [h.rank, h.name, h.score, h.cagr, h.sharpe, h.drawdown, h.assets, aliases[code]]));
formatNumbers(ranked, { "D9:D11": "0.00", "E9:E11": percentage, "F9:F11": "0.000", "G9:G11": percentage });
for (const [title, column, from, to, format, bounds] of [
  ["历史综合指数（满分 100）", "D", "B14", "E27", "0", { min: 0, max: 100 }],
  ["历史净年化", "E", "G14", "K27", "0%", { min: 0, max: 0.20 }],
  ["历史夏普比率", "F", "B29", "E42", "0.0", { min: 0, max: 2 }],
  ["历史最大回撤", "G", "G29", "K42", "0%", { min: -0.08, max: 0 }],
]) {
  chart(ranked, "bar", title, from, to, format, [{ name: title, categories: "'历史排名'!$I$9:$I$11",
    values: `'历史排名'!$${column}$9:$${column}$11` }], bounds);
}

setup(equity, "518880 每日账户净值与回撤", { B: 15, C: 14, D: 16, E: 15, F: 16, G: 17, H: 15, I: 17,
  J: 17, K: 15, L: 16, M: 15, N: 15, O: 15, P: 16, Q: 14 }, "Q", equityEnd);
value(equity, "B5", "日线来自腾讯公开行情。账户按收盘价估值，净值已计入模拟交易费用。");
const headings = prefix => rows.map(({ code }) => `${prefix} ${aliases[code]}`);
table(equity, 7, ["交易日期", "记录", ...headings("净值"), ...headings("回撤"), ...headings("现金"), ...headings("股数"),
  "ETF 收盘（元）", "图表日期"], data.records.map(record => [new Date(`${record.date}T00:00:00Z`), record.status,
  ...["nav", "drawdown", "cash", "shares"].flatMap(key => rows.map(({ code }) => record.accounts[code][key])),
  record.close, record.status === "期初资金" ? "期初" : record.date]));
equity.freezePanes.freezeRows(7);
formatNumbers(equity, { [`B8:B${equityEnd}`]: "yyyy-mm-dd", [`D8:F${equityEnd}`]: "0.0000", [`G8:I${equityEnd}`]: percentage,
  [`J8:L${equityEnd}`]: "#,##0.00", [`M8:O${equityEnd}`]: "#,##0", [`P8:P${equityEnd}`]: "0.000" });

setup(detail, "模拟盘指标定义与分位分", { ...standard, B: 33, C: 15, H: 13, I: 15, J: 15, K: 15 }, "K", 23);
value(detail, "B5", "综合指数权重");
detail.getRange("I5:K5").values = [metricKeys.map(key => data.weights[key])];
formatNumbers(detail, { "I5:K5": "0%" });
table(detail, 8, ["策略", "综合指数", "净年化", "夏普比率", "最大回撤", "权益（元）", "成交笔数",
  "年化分位分", "回撤分位分", "夏普分位分"], rows.map(s => [s.historical.name, null,
  s.live.cagr ?? missing, s.live.sharpe ?? (s.live.cagr == null ? missing : "无波动"), s.live.drawdown ?? missing,
  s.equity, s.trades, ...metricKeys.map(key => s.points[key])]));
for (let index = 0; index < rows.length; index++) {
  const row = 9 + index;
  detail.getRange(`C${row}`).formulas = [[`=IF(COUNT(I${row}:K${row})=3,SUMPRODUCT(I${row}:K${row},$I$5:$K$5),"${missing}")`]];
}
formatNumbers(detail, { "C9:C11": "0.00", "D9:D11": percentage, "E9:E11": "0.000", "F9:F11": percentage,
  "G9:G11": "#,##0.00", "H9:H11": "0", "I9:K11": "0.00" });
for (const [cell, note] of Object.entries({
  B13: "净年化按起始资金、最新权益和 365.25 日计算。夏普按 252 日、零无风险利率及日收益样本标准差计算。",
  B14: "最大回撤为含期初资金的净值序列相对历史峰值的最深跌幅。",
  B15: "各项分位分映射到冻结的 93 套历史候选分布。相等取平均名次，区间线性插值，超界取端点。",
  B16: "只估值的交易日计入净值。成交笔数按账本内实际记录的模拟成交统计。",
  B18: "行情来源：腾讯证券 518880 不复权日线及开盘分钟数据。每日公告复核见模拟账本。",
  B19: "历史排名来源：冻结的 93 套策略评价表，共同验证区间为 2022–2023 年。",
})) value(detail, cell, note);

book.recalculate();
for (const [index, item] of rows.entries()) {
  const expected = item.score ?? missing;
  const scored = overview.getRange(`D${9 + index}`).values[0][0];
  const matches = typeof expected === "number"
    ? Number.isFinite(scored) && Math.abs(scored - expected) <= 1e-9
    : scored === expected;
  if (!matches) {
    throw new Error(`Workbook score does not reconcile for ${item.code}: ${scored}`);
  }
}
if (previewDir) {
  await fs.mkdir(previewDir, { recursive: true });
  for (const [sheet, range, filename] of [[overview, data.session_count ? "A1:K46" : "A1:I15", "overview"],
    [ranked, "A1:K42", "ranking"], [equity, `A1:Q${Math.min(equityEnd, 21)}`, "equity"], [detail, "A1:K20", "metrics"]]) {
    const preview = await book.render({ sheetName: sheet.name, range, format: "png", scale: 1 });
    await fs.writeFile(path.join(previewDir, `${filename}.png`), new Uint8Array(await preview.arrayBuffer()));
  }
}
const file = await SpreadsheetFile.exportXlsx(book);
await file.save(output);
