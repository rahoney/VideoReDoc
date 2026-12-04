"""Reader bundle and offline graph rendering."""

import html
import json


def graph_html(result, *, output_language="ko"):
    """Deterministic HTML with visible data tables and inline editable definitions."""
    ko = output_language == "ko"
    en = not ko
    payload = json.dumps(result.get("graphs", []), ensure_ascii=False).replace(
        "<", "\\u003c"
    )
    sections = []
    for g in result.get("graphs", []):
        rows = "".join(
            "<tr><th>"
            + html.escape(str(label))
            + "</th>"
            + "".join("<td>" + str(s["values"][i]) + "</td>" for s in g["series"])
            + "</tr>"
            for i, label in enumerate(g["labels"])
        )
        heads = (
            "<th>"
            + html.escape(g["x_label"])
            + "</th>"
            + "".join("<th>" + html.escape(s["name"]) + "</th>" for s in g["series"])
        )
        axis_desc = (
            "The x-axis is "
            + html.escape(g["x_label"])
            + " and the y-axis is "
            + html.escape(g["y_label"])
            + "."
            if en
            else "가로축은 "
            + html.escape(g["x_label"])
            + "이고 세로축은 "
            + html.escape(g["y_label"])
            + "입니다."
        )
        sections.append(
            "<section><h2>"
            + html.escape(g["title"])
            + "</h2><p>"
            + html.escape(g["limitation"])
            + "</p><p>"
            + axis_desc
            + '</p><div class="plot"></div><table><thead><tr>'
            + heads
            + "</tr></thead><tbody>"
            + rows
            + "</tbody></table></section>"
        )
    lang_attr = html.escape(output_language, quote=True)
    dir_attr = ' dir="rtl"' if output_language == "ar" else ""
    header = (
        f"""<!doctype html><html lang="{lang_attr}"{dir_attr}><meta charset="utf-8"><title>Reproduced Graphs</title>
<style>body{{font:16px sans-serif;max-width:1100px;margin:2em auto;padding:1em}}table{{border-collapse:collapse}}td,th{{border:1px solid #aaa;padding:.5em}}svg{{width:100%;max-width:900px}}text{{font:14px sans-serif}}</style>
<h1>Reproduced Graphs from Verified Source Data</h1><p><a href="knowledge.md">Document</a> · <a href="data.json">Structured Data</a></p>"""
        if en
        else """<!doctype html><html lang="ko"><meta charset="utf-8"><title>재현 그래프</title>
<style>body{font:16px sans-serif;max-width:1100px;margin:2em auto;padding:1em}table{border-collapse:collapse}td,th{border:1px solid #aaa;padding:.5em}svg{width:100%;max-width:900px}text{font:14px sans-serif}</style>
<h1>원본에서 확인한 데이터의 재현 그래프</h1><p><a href="knowledge.md">해설 문서</a> · <a href="data.json">구조화 데이터</a></p>"""
    )
    def_heading = "Graph Definitions" if en else "재현 정의"
    return (
        header
        + "".join(sections)
        + f'\n<h2>{def_heading}</h2><pre id="definitions"></pre><script id="graph-data" type="application/json">'
        + payload
        + """</script>
<script>
const graphs=JSON.parse(document.getElementById('graph-data').textContent);
document.getElementById('definitions').textContent=JSON.stringify(graphs,null,2);
const ns='http://www.w3.org/2000/svg';
function elem(name,attrs,text){const n=document.createElementNS(ns,name);for(const[k,v]of Object.entries(attrs))n.setAttribute(k,v);if(text!==undefined)n.textContent=text;return n;}
graphs.forEach((g,i)=>{const s=elem('svg',{viewBox:'0 0 900 400',role:'img','aria-label':g.title});
const values=g.series.flatMap(x=>x.values),lo=Math.min(0,...values),hi=Math.max(1,...values),span=hi-lo||1;
const y=v=>330-(v-lo)/span*270;const w=760/g.labels.length,colors=['#2864ba','#d86231','#32845c','#9256ad'];
s.append(elem('line',{x1:80,x2:850,y1:y(0),y2:y(0),stroke:'#333'}));
s.append(elem('text',{x:15,y:25},g.y_label));s.append(elem('text',{x:370,y:395},g.x_label));
for(let j=0;j<=5;j++){const v=lo+span*j/5;s.append(elem('text',{x:5,y:y(v)+5},Number(v.toPrecision(4)).toString()));}
g.labels.forEach((label,j)=>s.append(elem('text',{x:80+w*(j+.5),y:355,'text-anchor':'middle'},label)));
g.series.forEach((series,k)=>{let pts=[];series.values.forEach((v,j)=>{const x=80+w*(j+.5);pts.push(x+','+y(v));if(g.kind==='bar'){const bw=w*.7/g.series.length;const bx=80+w*j+w*.15+bw*k;s.append(elem('rect',{x:bx,y:Math.min(y(v),y(0)),width:bw*.9,height:Math.abs(y(v)-y(0)),fill:colors[k%4]}));}else{s.append(elem('circle',{cx:x,cy:y(v),r:4,fill:colors[k%4]}));}});if(g.kind==='line')s.append(elem('polyline',{points:pts.join(' '),fill:'none',stroke:colors[k%4],'stroke-width':2}));s.append(elem('text',{x:100+k*220,y:380,fill:colors[k%4]},series.name));});document.querySelectorAll('.plot')[i].append(s);});
</script></html>"""
    )
