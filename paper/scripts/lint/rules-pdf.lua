-- Rules on the PDF itself: the form requirements of the call, checked on the output so they
-- hold whatever the sources look like. Need poppler-utils (pdfinfo, pdffonts, pdftohtml,
-- pdftotext). Profiles: tdk (the call), thesis (the faculty's thesis guide).
local C = require("lintcore")
local rule, fail, warn, note = C.rule, C.fail, C.warn, C.note
local MM = 72 / 25.4
local lfs = require("lfs")

local PROFILES = {
  tdk = { name = "TDK call", size = { 11.5, 12.5 }, pitch = { 1.0, 1.35 }, margin = { 15, 35 }, pages = { 30, 35 }, pages_gate = true,
    needs = { "Abstract", "Kivonat|Összefoglaló|Tartalmi összefoglaló", "generatív mesterséges intelligencia|generatív MI|Generative Artificial Intelligence" }, forbids = { "HALLGATÓI NYILATKOZAT" } },
  thesis = { name = "faculty thesis guide", size = { 10.5, 12.5 }, pitch = { 1.4, 2.0 }, margin = { 24, 40 }, pages = { 30, 90 }, pages_gate = false,
    needs = { "Abstract", "Kivonat|Összefoglaló", "HALLGATÓI NYILATKOZAT", "generatív mesterséges intelligencia|generatív MI|Generative Artificial Intelligence" }, forbids = {} },
}
local function profile() return PROFILES[C.opts.profile] or PROFILES.tdk end
local function pdf() return C.bpath(C.opts.doc .. ".pdf") end

-- parsed pdftohtml XML, cached; nil and the reason when there is nothing to read, so that a rule
-- is skipped rather than passed on a PDF of no pages
local parsed
local function doc()
  if parsed then return parsed end
  if not C.have("pdftohtml") then return nil, "pdftohtml not installed" end
  if not C.exists(pdf()) then return nil, "no " .. pdf() .. " (pdf-file fails on it)" end
  -- -nodrm: a PDF that forbids copying its text is read all the same, as pdftotext reads it;
  -- pdftohtml would refuse it otherwise, and -q hides the refusal
  local xml = C.run(string.format("pdftohtml -xml -i -q -nodrm -zoom 1 -stdout %q", pdf())) or ""
  local d = { pages = {}, fonts = {}, outline = {} }
  local page
  local depth = 0
  for line in xml:gmatch("[^\n]+") do
    local num, h, w = line:match('<page number="(%d+)"[^>]-height="(%d+)" width="(%d+)"')
    if num then page = { n = tonumber(num), h = tonumber(h), w = tonumber(w), texts = {} }; d.pages[#d.pages + 1] = page end
    local id, size, family = line:match('<fontspec id="(%d+)" size="(%d+)" family="([^"]*)"')
    if id then d.fonts[id] = { size = tonumber(size), family = family:gsub("^%u%u%u%u%u%u%+", ""), chars = 0 } end
    local top, left, width, height, font, text = line:match('<text top="(%d+)" left="(%d+)" width="(%d+)" height="(%d+)" font="(%d+)">(.*)</text>')
    if top and page then
      text = text:gsub("<[^>]+>", "")
      page.texts[#page.texts + 1] = { top = tonumber(top), left = tonumber(left), w = tonumber(width), h = tonumber(height), font = font, text = text }
      if d.fonts[font] then d.fonts[font].chars = d.fonts[font].chars + #text end
    end
    if line:match("<outline>") then depth = depth + 1 elseif line:match("</outline>") then depth = depth - 1 end
    local ip, it = line:match('<item page="(%d+)">(.*)</item>')
    if ip then d.outline[#d.outline + 1] = { page = tonumber(ip), title = it:gsub("<[^>]+>", ""), depth = depth } end
  end
  parsed = d
  return d
end
local function body_font(d)
  local best
  for id, f in pairs(d.fonts) do if not best or f.chars > best.chars then best = f; best.id = id end end
  return best
end
local function is_serif(fam)
  fam = fam:lower()
  -- sfrm is cm-super's Computer Modern Roman, under the name T1 LaTeX embeds (its sans is sfss, not on this list)
  for _, p in ipairs({ "times", "termes", "nimbus", "libertin", "garamond", "palatino", "pagella", "charter", "minion", "cambria", "georgia", "stix", "crimson", "baskerville", "caslon", "lmroman", "cmr", "sfrm", "latin modern roman", "computer modern", "utopia", "erewhon", "source serif", "noto serif", "dejavu serif", "liberation serif", "gentium", "alegreya", "merriweather", "charis", "bookman", "century", "schola", "bonum", "newtx", "txfonts", "tex gyre termes", "junicode" }) do
    if fam:find(p, 1, true) then return true end
  end
  return false
end
local function is_times(fam) fam = fam:lower(); return fam:find("times", 1, true) or fam:find("termes", 1, true) or fam:find("nimbus", 1, true) or fam:find("newtx", 1, true) or fam:find("liberation serif", 1, true) end

rule("pdf-file", "pdf", "check", "polish", "the PDF exists, is A4, under 15 MB (our safeguard, from the faculty's thesis guideline), with title and author metadata and every font that draws text embedded; a Type 3 font is a warning", function()
  if not C.exists(pdf()) then fail(nil, nil, "no " .. pdf() .. ": build first"); return end
  if not C.have("pdfinfo") then C.skip("pdfinfo not installed (poppler-utils)"); return end
  local info = C.run(string.format("pdfinfo %q", pdf())) or ""
  local w, h = info:match("Page size:%s+([%d%.]+) x ([%d%.]+) pts")
  w, h = tonumber(w), tonumber(h)
  if not (w and math.abs(w - 595.3) < 3 and math.abs(h - 841.9) < 3) then fail(nil, nil, string.format("page size %s x %s pt is not A4", tostring(w), tostring(h))) end
  local title = C.trim(info:match("Title:%s*([^\n]*)") or "")
  local author = C.trim(info:match("Author:%s*([^\n]*)") or "")
  if title == "" or title:match("TODO") or title:match("Elektronikus terel") then fail("draft.tex", nil, "PDF title metadata is empty or a placeholder", "set \\vikcim") end
  if author == "" or author:match("Gipsz") then fail("draft.tex", nil, "PDF author metadata is empty or the sample author") end
  local size = lfs.attributes(pdf(), "size") or 0
  if size > 15 * 1024 * 1024 then fail(nil, nil, string.format("PDF is %.1f MB; we allow 15 MB, the limit in the faculty's thesis guideline", size / 1048576))
  elseif size > 10 * 1024 * 1024 then warn(nil, nil, string.format("PDF is %.1f MB; we allow 15 MB, the limit in the faculty's thesis guideline", size / 1048576)) end
  local fonts = C.run(string.format("pdffonts %q", pdf())) or ""
  -- pdffonts lists every font a page or figure declares, pdftohtml only those that draw text: a
  -- figure export (jsPDF) declares the base fonts and draws none of them. pdftohtml drops the
  -- subset prefix (doc() does) and the style after a hyphen or comma, so the names are compared
  -- without either, and without spaces. The key may only be coarse: fonts that share it all count
  -- as drawn, so the check fails more, never less. Without pdftohtml, or when it read no page,
  -- every font counts as drawn
  local function base(name) return (name:gsub("^%u%u%u%u%u%u%+", ""):gsub("[-,].*$", ""):gsub("%s+", ""):lower()) end
  local drawn
  local d = doc()
  if d and #d.pages > 0 then drawn = {}; for _, f in pairs(d.fonts) do drawn[base(f.family)] = true end end
  -- the columns are those of the dashed line under the header. A name may hold spaces (Times New
  -- Roman), and a name longer than its column pushes the rest of the line right; the columns after
  -- the name have fixed widths, so they are counted from the line's end
  local rows = {}
  for l in fonts:gmatch("[^\n]+") do rows[#rows + 1] = l end
  local dashes, cols = rows[2] or "", {}
  for a, b in dashes:gmatch("()%-+()") do cols[#cols + 1] = { a, b - 1 } end
  local function column(l, i)
    local shift = #l - #dashes
    if i == 1 then return C.trim(l:sub(1, cols[1][2] + shift)) end
    return C.trim(l:sub(cols[i][1] + shift, cols[i][2] + shift))
  end
  local type3 = 0
  local unembedded = {} -- one finding per name: pdffonts lists one line per font object, and each figure brings its own
  for n = 3, #rows do
    local l = rows[n]
    local name, typ, emb
    if #cols >= 4 then name, typ, emb = column(l, 1), column(l, 2), column(l, 4) end
    if name == "" then name = nil end
    if emb == "no" and (not drawn or not name or drawn[base(name)]) and not unembedded[name or l] then
      unembedded[name or l] = true
      fail(nil, nil, "font not embedded: " .. (name or l))
    end
    if typ and typ:match("Type 3") then type3 = type3 + 1 end
  end
  -- a Type 3 font draws its glyphs as PDF procedures, and pdffonts names it [none]. In the
  -- first-place papers they came from figure exports, were vector and printed without fault; a
  -- Type 3 font can also be a bitmap, which prints blurred, so it is worth a look, not a failure
  if type3 > 0 then
    warn(nil, nil, string.format("%d Type 3 font%s, usually a figure's text exported as drawn glyphs: check that the figure prints sharp", type3, type3 == 1 and "" or "s"),
      "to avoid them, export the figure with its text in embedded TrueType or Type 1 fonts: in Matplotlib, try pdf.fonttype: 42; from a diagram tool, a vector PDF with the fonts embedded")
  end
  local pages = tonumber(info:match("Pages:%s*(%d+)")) or 0
  return string.format("pages=%d size=%.1fMB", pages, size / 1048576)
end)

rule("pdf-font", "pdf", "check", "polish", "the body font is a serif at 12 pt (Times New Roman or another readable serif, the call says)", function()
  local d, why = doc(); if not d then C.skip(why); return end
  local p = profile()
  local bf = body_font(d); if not bf then fail(nil, nil, "no text found in the PDF"); return end
  if not is_serif(bf.family) then fail("include/packages.tex", nil, string.format("body font %s is not a serif; the %s asks for Times New Roman or another readable serif", bf.family, p.name))
  elseif not is_times(bf.family) then warn("include/packages.tex", nil, string.format("body font is %s, a serif but not Times; the call names Times New Roman, and Times sets about seven percent more text per page", bf.family)) end
  if bf.size < p.size[1] or bf.size > p.size[2] then fail("draft.tex", nil, string.format("body font size is %d pt; the %s asks for %s", bf.size, p.name, C.opts.profile == "tdk" and "12 pt" or "11-12 pt")) end
  return string.format("font=%s size=%dpt", bf.family, bf.size)
end)

rule("pdf-spacing", "pdf", "check", "polish", "line spacing of the body text is single (the call) or one-and-a-half (a thesis), measured from the line pitch", function()
  local d, why = doc(); if not d then C.skip(why); return end
  local p = profile(); local bf = body_font(d); if not bf then return end
  local deltas = {}
  for _, page in ipairs(d.pages) do
    local prev
    for _, t in ipairs(page.texts) do
      if t.font == bf.id and t.w > page.w * 0.5 then -- full lines of body text only
        if prev and t.top > prev.top then local dt = t.top - prev.top; if dt < bf.size * 3 then deltas[#deltas + 1] = dt end end
        prev = t
      end
    end
  end
  -- the pitch is the most common delta: the lines inside a paragraph share it, and a paragraph
  -- break or a heading adds to it (the median read a sparse draft of one-line paragraphs as its
  -- paragraph pitch). pdftohtml rounds positions to whole points, so a 14.5 pt pitch reads 14 and
  -- 15 by turns: the deltas are counted in windows of a point, and the pitch is the mean of the
  -- fullest window, the smaller on a tie
  local count = {}
  for _, dt in ipairs(deltas) do count[dt] = (count[dt] or 0) + 1 end
  local pitch, best
  for d, n in pairs(count) do
    local sum, total = d * n, n
    for e, m in pairs(count) do if e > d and e <= d + 1 then sum, total = sum + e * m, total + m end end
    if not best or total > best or (total == best and sum / total < pitch) then pitch, best = sum / total, total end
  end
  if #deltas < 20 then
    warn(nil, nil, string.format("only %d line pitches to measure%s: too little body text to judge the spacing", #deltas, pitch and string.format(" (most common %.1f pt)", pitch) or ""))
    return
  end
  local ratio = pitch / bf.size
  if ratio < p.pitch[1] or ratio > p.pitch[2] then
    fail("draft.tex", nil, string.format("line pitch is %.1f pt at %d pt, %.2f times the font size; the %s asks for %s", pitch, bf.size, ratio, p.name, C.opts.profile == "tdk" and "single spacing (about 1.2)" or "one-and-a-half spacing (about 1.8)"))
  end
  return string.format("pitch=%.1fpt ratio=%.2f", pitch, ratio)
end)

rule("pdf-margins", "pdf", "check", "polish", "margins on every text page are within the call's 1.5-3.5 cm (a thesis: 2.5 cm plus binding), measured from the text", function()
  local d, why = doc(); if not d then C.skip(why); return end
  local p = profile(); local bf = body_font(d); if not bf then return end
  local worst = { left = 1e9, right = 1e9, top = 1e9, bottom = 1e9 }; local worstpage = {}
  local typical = { left = {}, right = {}, top = {}, bottom = {} }
  local final = C.opts.doc == "final" or C.opts.doc == "paper-final" or C.phase() == "submit"
  for _, page in ipairs(d.pages) do
    local body = 0; for _, t in ipairs(page.texts) do if t.font == bf.id then body = body + 1 end end
    if body >= 10 then
      local l, r, tp, b = 1e9, 0, 1e9, 0
      -- the text column's right edge: a draft's todonotes margin notes (\todo[noinline]) sit just right of it, in the margin. The final build and the submit phase have
      -- none, so there everything past the edge is text: the last run of a listing or an equation that overflows starts there too
      local edge, lowest = 0, 0
      for _, t in ipairs(page.texts) do
        if t.font == bf.id then edge = math.max(edge, t.left + t.w) end
        lowest = math.max(lowest, t.top)
      end
      for _, t in ipairs(page.texts) do
        local f = d.fonts[t.font]
        -- arabic or roman: the front matter (abstracts, contents) is numbered i, ii, ...; in the lower
        -- fifth, as off-template geometries set the number well above the page edge (2021-peter: at 85%),
        -- and the page's lowest run: a number in a table's last row is text, and so is its overflow
        local pagenum = (t.text:match("^%s*%d+%s*$") or t.text:match("^%s*[ivxlcIVXLC]+%s*$")) and t.top > page.h * 0.8 and t.top >= lowest - 1
        local margin_note = not final and t.left > edge - 6 * MM
        if f and f.size >= 9 and not pagenum and not margin_note then
          l = math.min(l, t.left); r = math.max(r, t.left + t.w); tp = math.min(tp, t.top); b = math.max(b, t.top + t.h)
        end
      end
      local m = { left = l / MM, right = (page.w - r) / MM, top = tp / MM, bottom = (page.h - b) / MM }
      for k, v in pairs(m) do
        typical[k][#typical[k] + 1] = v
        if v < worst[k] then worst[k] = v; worstpage[k] = page.n end
      end
    end
  end
  if #typical.left == 0 then warn(nil, nil, "no text pages found"); return end
  for _, k in ipairs({ "left", "right", "top", "bottom" }) do
    -- the smallest margin over the text pages: chapter openings and short last pages leave more room, which is not a wide margin
    -- 2 mm of slack: a line-final period or comma measured by its advance box ends past the text edge
    if worst[k] < p.margin[1] - 2 then fail(nil, nil, string.format("%s margin is %.1f mm on page %d; the %s asks for at least %d mm", k, worst[k], worstpage[k], p.name, p.margin[1])) end
    if worst[k] > p.margin[2] + 1 then fail(nil, nil, string.format("%s margin is at least %.1f mm on every page; the %s allows at most %d mm", k, worst[k], p.name, p.margin[2])) end
  end
  return string.format("min l/r/t/b=%.0f/%.0f/%.0f/%.0f mm", worst.left, worst.right, worst.top, worst.bottom)
end)

-- the page's math scripts: TeX sets a sub- or superscript smaller than its base, 7 pt in a 10 pt
-- table, so its size says nothing about the text's. A run of up to three characters that touches a
-- larger run or another script is one; a figure label stands alone and is not. Left to right, so
-- that the k of a (k) reaches the base through its parenthesis
local function math_scripts(d, page)
  local runs = {}
  for _, t in ipairs(page.texts) do if d.fonts[t.font] then runs[#runs + 1] = t end end
  table.sort(runs, function(a, b) return a.left < b.left end)
  local function touch(a, b)
    return a.left <= b.left + b.w + 1 and b.left <= a.left + a.w + 1 and a.top <= b.top + b.h + 1 and b.top <= a.top + a.h + 1
  end
  local scripts = {}
  for _, t in ipairs(runs) do
    local text = C.trim(t.text)
    if (utf8.len(text) or #text) <= 3 then
      for _, o in ipairs(runs) do
        if o ~= t and touch(t, o) and (d.fonts[o.font].size > d.fonts[t.font].size or scripts[o]) then scripts[t] = true; break end
      end
    end
  end
  return scripts
end

-- 10 pt: the call asks for it in figures and tables, labels included ("10 pt alatti betűméret
-- kerülendő címkéken is"). A footnote is 10 pt in the 12 pt class; math scripts are set smaller than
-- their base and are not counted
rule("pdf-smalltext", "pdf", "advice", "polish", "text below 10 pt, the call's minimum in figures and tables, labels included; listings show up here too, math sub- and superscripts do not", function()
  local d, why = doc(); if not d then C.skip(why); return end
  local perpage, total, smallest = {}, 0, 99
  -- the draft appends the guide, whose pages are not the paper's: stop at its first part
  local guide = math.huge
  for _, it in ipairs(d.outline) do if it.title:match("^Guide:") then guide = math.min(guide, it.page) end end
  for _, page in ipairs(d.pages) do
    if page.n >= guide then break end
    local scripts = math_scripts(d, page)
    for _, t in ipairs(page.texts) do
      local f = d.fonts[t.font]
      if f and f.size < 10 and #C.trim(t.text) > 0 and not scripts[t] then perpage[page.n] = (perpage[page.n] or 0) + 1; total = total + 1; smallest = math.min(smallest, f.size) end
    end
  end
  local pages = {}
  for n, c in pairs(perpage) do pages[#pages + 1] = n end
  table.sort(pages)
  if total > 0 then
    local list = {}
    for i, n in ipairs(pages) do if i <= 12 then list[#list + 1] = string.format("%d (%d)", n, perpage[n]) end end
    warn(nil, nil, string.format("%d text runs below 10 pt, smallest %d pt, on pages %s%s: figure labels and table text must be readable in print", total, smallest, table.concat(list, ", "), #pages > 12 and ", ..." or ""))
  end
  return string.format("runs<10pt=%d pages=%d", total, #pages)
end)

-- the position of the first numbered chapter among the .toc's chapter lines; nil without a .toc.
-- hyperref writes a bookmark for every \contentsline of the toc, so the outline's depth-1 items
-- are these lines in order, and the position maps the chapter to its PDF page whatever its title
local function first_numbered_chapter()
  local i = 0
  for _, l in ipairs(C.lines(C.bpath(C.opts.doc .. ".toc"))) do
    local title = l:match("^\\contentsline%s*{chapter}(%b{})")
    if title then
      i = i + 1
      if title:find("\\numberline", 1, true) then return i end
    end
  end
end

rule("pdf-pages", "pdf", "check", "submit", "main text pages counted from the PDF outline, first chapter to the page before the back matter: 30-35 for the TDK", function()
  local d, why = doc(); if not d then C.skip(why); return end
  local p = profile()
  local chapters = {}
  for _, it in ipairs(d.outline) do if it.depth == 1 then chapters[#chapters + 1] = it end end
  -- the main text starts at the .toc's first numbered chapter; without a .toc, at the chapter
  -- numbered 1 or called Introduction
  local start, stop
  local first = first_numbered_chapter()
  local from = first and chapters[first] and first
  if not from then
    for i, it in ipairs(chapters) do
      local t = it.title
      if t:match("^1%s") or t:match("^Chapter 1") or t:match("^Introduction") or t:match("^Bevezet") then from = i; break end
    end
  end
  if not from then fail(nil, nil, "no first chapter in the PDF outline: cannot count the main text (hyperref bookmarks missing, or no numbered chapter in " .. C.opts.doc .. ".toc?)"); return end
  start = chapters[from].page
  for i = from + 1, #chapters do
    local t = chapters[i].title
    if t:match("Acknowledg") or t:match("Köszönet") or t:match("List of Figures") or t:match("Ábrák") or t:match("Bibliograph") or t:match("References") or t:match("Irodalom") or t:match("Appendi") or t:match("Függelék") or t:match("Hallgatói nyilatkozat") or t:match("Acronyms") then stop = chapters[i].page - 1; break end
  end
  stop = stop or #d.pages
  local n = stop - start + 1
  local msg = string.format("main text is %d PDF pages (%d-%d by the outline); the %s asks for %d-%d", n, start, stop, p.name, p.pages[1], p.pages[2])
  if C.draft_build() then msg = msg .. ", counted on the draft with its notes; make check-submit counts the final build" end
  if n < p.pages[1] or n > p.pages[2] then if p.pages_gate and not C.draft_build() then fail(nil, nil, msg) else warn(nil, nil, msg) end else note(nil, nil, msg) end
  return string.format("pages=%d", n)
end)

rule("pdf-parts", "pdf", "check", "submit", "the parts we require are in the PDF: abstracts in both languages, the AI declaration, the table of contents; and the parts that must not be there are not", function()
  if not C.have("pdftotext") then C.skip("pdftotext not installed"); return end
  if not C.exists(pdf()) then C.skip("no " .. pdf() .. " (pdf-file fails on it)"); return end
  local p = profile()
  local text = C.run(string.format("pdftotext -layout %q -", pdf())) or ""
  for _, alt in ipairs(p.needs) do
    local found = false
    for a in alt:gmatch("[^|]+") do if text:find(a, 1, true) then found = true end end
    if not found then fail(nil, nil, "missing from the PDF: " .. alt:gsub("|", " or ")) end
  end
  for _, f in ipairs(p.forbids) do if text:find(f, 1, true) then warn(nil, nil, f .. " is in the PDF; the TDK call says to leave the student declaration out") end end
  -- Word heads it "Table of contents" or "Tartalom". The bare word opens many a Hungarian sentence
  -- and heads many a table column, so it counts only on its own line in the first ten pages, with
  -- an entry ending in a page number among the three lines after it
  local function word_toc()
    local pageno = 1
    local ls = {}
    for l in (text:gsub("\f", "\n\f")):gmatch("[^\n]+") do
      if l:find("\f", 1, true) then pageno = pageno + 1; l = l:gsub("\f", "") end
      if pageno > 10 then break end
      if l:match("%S") then ls[#ls + 1] = l end
    end
    for i, l in ipairs(ls) do
      if l:match("^%s*Tartalom%s*$") then
        for j = i + 1, math.min(i + 3, #ls) do
          if ls[j]:match("%S[%.%s][%.%s]+%d+%s*$") then return true end
        end
      end
    end
  end
  if not (text:find("Contents", 1, true) or text:find("Table of contents", 1, true) or text:find("Tartalomjegyzék", 1, true) or word_toc()) then fail(nil, nil, "no table of contents") end
  if not (text:find("Budapest University of Technology", 1, true) or text:find("Budapesti Műszaki", 1, true)) then fail(nil, nil, "the title page does not name the university") end
  for _, m in ipairs({ "[link?]", "[?]", "[missing]", "[citation needed]" }) do
    if text:find(m, 1, true) then fail(nil, nil, m .. " is printed in the PDF: a placeholder left in the text, or an undefined citation") end
  end
  -- whole words: XXXVI. OTDK in a reference is a year, not a placeholder
  for _, m in ipairs({ "TBD", "XXX", "FIXME" }) do
    if text:find("%f[%w]" .. m .. "%f[%W]") then fail(nil, nil, m .. " is printed in the PDF: a placeholder left in the text") end
  end
  -- ChatGPT's copy keeps :contentReference[oaicite:0]index=0 in the text, usually in a reference
  -- field; only the inner word, because a line break can split the rest
  if text:find("oaicite", 1, true) then fail(nil, nil, "an AI assistant's citation marker (oaicite) is printed in the PDF: text pasted from a chat; check that passage against its source") end
  -- the draft prints its todos and beats on purpose; only the final build must be clean of them
  local report = C.draft_build() and note or fail
  if text:find("TODO", 1, true) then
    local n = C.count(text, "TODO"); report(nil, nil, n .. " TODO still printed in the PDF" .. (C.draft_build() and " (the draft shows them; the final build must not)" or ""))
  end
  if text:find("Beat%.") or text:find("Establishes:") then report(nil, nil, C.draft_build() and "beats are printed, as the draft does; the final build must not" or "beats are printed: this is the draft, not the final build") end
end)
