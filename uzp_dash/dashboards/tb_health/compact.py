"""Упаковка автономного HTML-отчёта для передачи в одном файле."""
import base64
import gzip
from html import escape


def compact_report(html: str, title: str) -> str:
    compressed = gzip.compress(html.encode("utf-8"), compresslevel=6, mtime=0)
    payload = base64.b64encode(compressed).decode("ascii")
    return f"""<!doctype html>
<html lang="ru"><meta charset="utf-8"><title>{escape(title)}</title>
<body><p id="status">Открываем отчёт…</p>
<noscript>Для открытия отчёта включите JavaScript.</noscript>
<script type="application/octet-stream" id="report">{payload}</script>
<script>
(async function () {{
  try {{
    const data = document.getElementById('report').textContent;
    const chunks = [];
    for (let i = 0; i < data.length; i += 65536) {{
      const binary = atob(data.slice(i, i + 65536));
      chunks.push(Uint8Array.from(binary, ch => ch.charCodeAt(0)));
    }}
    const stream = new Blob(chunks).stream().pipeThrough(new DecompressionStream('gzip'));
    const html = await new Response(stream).text();
    document.open();
    document.write(html);
    document.close();
  }} catch (error) {{
    document.getElementById('status').textContent =
      'Не удалось открыть отчёт. Откройте файл в актуальной версии браузера.';
    console.error(error);
  }}
}})();
</script></body></html>"""
