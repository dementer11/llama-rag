const $ = (selector) => document.querySelector(selector);
const history = new Map();
let snapshot = null;
$("#main-link").href = `${location.protocol}//${location.hostname}:8080/`;

const esc = (value) => String(value ?? "—").replace(/[&<>"']/g, (char) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[char]);
const bytes = (value) => { const n=Number(value||0); if(!n)return "0 Б"; const u=["Б","КБ","МБ","ГБ","ТБ"]; const i=Math.min(Math.floor(Math.log(n)/Math.log(1024)),u.length-1); return `${(n/1024**i).toFixed(i>1?1:0)} ${u[i]}`; };
const duration = (seconds) => { const s=Math.max(0,Number(seconds||0)); const d=Math.floor(s/86400),h=Math.floor(s%86400/3600),m=Math.floor(s%3600/60); return [d&&`${d}д`,h&&`${h}ч`,m&&`${m}м`,`${Math.floor(s%60)}с`].filter(Boolean).join(" "); };
const date = (value) => value ? new Date(value).toLocaleString("ru-RU") : "—";
const pct = (value) => Math.max(0,Math.min(100,Number(value||0)));
const number = (value) => Number.isFinite(Number(value)) ? Number(value) : 0;
const metric = (value, suffix="%") => value===null||value===undefined||value===""?"—":`${value}${suffix}`;
const device = (service) => { const raw=String(service?.device||"").toLowerCase(); if(raw.includes("cpu"))return "CPU"; const physical=service?.physical_gpu_index; if(physical!==null&&physical!==undefined&&!['cpu','unknown'].includes(String(physical).toLowerCase()))return `GPU ${physical}`; if(/gpu|cuda|vulkan/.test(raw))return "GPU"; return "не определено"; };
const kv = (rows,className="") => `<div class="kv ${className}">${rows.map(([k,v])=>`<span>${esc(k)}</span><b>${esc(v)}</b>`).join("")}</div>`;

function renderServices(data){
  const {ocr,summary,ocr_queue:queue}=data.services;
  const ocrClass=ocr.state==="error"?"bad-text":ocr.state==="ready"?"ok-text":"warn-text";
  const summaryReady=summary.model_state==="ready";
  $("#services").innerHTML=`
    <article class="card"><h3>OCR</h3><div class="value ${ocrClass}">${esc(device(ocr))}</div><div class="sub">${esc(ocr.state)}${ocr.error?` · ${esc(ocr.error)}`:""}</div>${kv([["Модель",ocr.model],["Тип",ocr.dtype],["Пайплайн",ocr.pipeline],["Пик GPU",ocr.peak_gpu_mb==null?"нет данных":`${ocr.peak_gpu_mb} МБ`]])}</article>
    <article class="card"><h3>Обзор документов</h3><div class="value ${summaryReady?"ok-text":"warn-text"}">${esc(device(summary))}</div><div class="sub">${esc(summary.model_state||summary.status)}</div>${kv([["Модель",summary.model],["Устройство",summary.device],["Очередь",summary.queue??"—"],["Ошибка",summary.detail||summary.error||"нет"]])}</article>
    <article class="card"><h3>Очередь</h3><div class="value">${esc(queue)}</div><div class="sub">заданий ожидают OCR</div>${kv([["Последних заданий",data.jobs.length],["Процесс",`PID ${data.system.pid}`],["Работает",duration(data.system.uptime_seconds)],["Обновлено",new Date(data.generated_at).toLocaleTimeString("ru-RU")]])}</article>`;
  const alerts=[];
  if(device(ocr)==="CPU"&&ocr.engine!=="mock")alerts.push('<div class="alert">OCR фактически работает на CPU. Видеокарта для распознавания не используется.</div>');
  if(ocr.error)alerts.push(`<div class="alert bad">Ошибка OCR: ${esc(ocr.error)}</div>`);
  if(summary.status==="unavailable")alerts.push(`<div class="alert bad">Подготовка обзора недоступна: ${esc(summary.detail)}</div>`);
  $("#alerts").innerHTML=alerts.join("");
}

function renderGpus(gpu){
  $("#gpu-error").textContent=[gpu.error,gpu.extra_error,gpu.dmon_error,gpu.process_error,gpu.pmon_error].filter(Boolean).join(" · ");
  $("#gpus").innerHTML=gpu.devices.length?gpu.devices.map((g)=>{
    const sm=number(g.sm_util_pct??g.gpu_util_pct),mem=number(g.memory_controller_util_pct??g.memory_util_pct),enc=number(g.encoder_util_pct),dec=number(g.decoder_util_pct);
    const vram=pct(number(g.memory_used_mb)/Math.max(1,number(g.memory_total_mb))*100),power=pct(number(g.power_draw_w)/Math.max(1,number(g.power_limit_w))*100),temp=pct(number(g.temperature_c)/90*100);
    const active=[["CUDA / SM",sm],["Контроллер памяти",mem],["NVENC",enc],["NVDEC",dec],["JPEG",number(g.jpeg_util_pct)],["Optical Flow",number(g.ofa_util_pct)]].filter(([,value])=>value>0);
    const engine=(label,value)=>`<div class="engine ${value>0?"active":""}"><span>${label}</span><b>${metric(value)}</b></div>`;
    return `<article class="card gpu-card"><div class="gpu-head"><div><h3>${esc(g.name)}</h3><p>${esc(g.bus_id)} · ${esc(g.uuid)}</p></div><span class="gpu-index">GPU ${esc(g.index)}</span></div><div class="engine-grid">${engine("CUDA / SM",sm)}${engine("Память",mem)}${engine("NVENC",enc)}${engine("NVDEC",dec)}</div><div class="gpu-bars"><div><div class="sub"><span>VRAM</span><b>${esc(g.memory_used_mb)} / ${esc(g.memory_total_mb)} МБ</b></div><div class="bar memory"><i style="width:${vram}%"></i></div></div><div><div class="sub"><span>Температура</span><b>${metric(g.temperature_c," °C")}</b></div><div class="bar"><i style="width:${temp}%"></i></div></div><div><div class="sub"><span>Питание</span><b>${metric(g.power_draw_w," Вт")} / ${metric(g.power_limit_w," Вт")}</b></div><div class="bar"><i style="width:${power}%"></i></div></div></div><div class="active-units"><span>Сейчас активно</span>${active.length?active.map(([label,value])=>`<b class="unit-chip">${label} ${value}%</b>`).join(""):'<b class="unit-chip">ожидание</b>'}</div>${kv([["Графика / SM",`${metric(g.clock_graphics_mhz," МГц")} / ${metric(g.clock_sm_mhz," МГц")}`],["Видео / память",`${metric(g.clock_video_mhz," МГц")} / ${metric(g.clock_memory_mhz," МГц")}`],["PCIe",`Gen ${esc(g.pcie_gen_current)} ×${esc(g.pcie_width_current)} · максимум Gen ${esc(g.pcie_gen_max)} ×${esc(g.pcie_width_max)}`],["PCIe приём / отправка",`${metric(g.pcie_rx_mb_s," МБ/с")} / ${metric(g.pcie_tx_mb_s," МБ/с")}`],["BAR1",metric(g.bar1_used_mb," МБ")],["Температура памяти",metric(g.memory_temperature_c," °C")],["Вентилятор",metric(g.fan_speed_pct)],["P-state / режим",`${esc(g.pstate)} · ${esc(g.compute_mode)}`],["ECC",g.ecc_mode??"не поддерживается"],["Драйвер / VBIOS",`${esc(g.driver_version)} · ${esc(g.vbios_version)}`]],"gpu-details")}</article>`;
  }).join(""):'<article class="card"><div class="value warn-text">Нет данных</div><div class="sub">nvidia-smi не вернул список устройств</div></article>';
  $("#gpu-processes").innerHTML=gpu.processes.length?gpu.processes.map((p)=>`<tr class="gpu-process ${p.is_service?"service":""}"><td>GPU ${esc(p.gpu_index)}</td><td><span class="component-name"><b>${esc(p.component)}</b>${p.model?`<small>${esc(p.model)}</small>`:""}</span></td><td>${esc(p.pid)}</td><td>${esc(p.type)}</td><td class="${number(p.sm_util_pct)>0?"metric-live":""}">${metric(p.sm_util_pct)}</td><td class="${number(p.memory_controller_util_pct)>0?"metric-live":""}">${metric(p.memory_controller_util_pct)}</td><td>${metric(p.encoder_util_pct)}</td><td>${metric(p.decoder_util_pct)}</td><td>${p.used_memory_mb===null||p.used_memory_mb===undefined?"WDDM":`${esc(p.used_memory_mb)} МБ`}</td><td>${esc(p.process_name)}</td></tr>`).join(""):'<tr><td colspan="10">GPU-процессы не найдены</td></tr>';
  gpu.devices.forEach((g)=>{const key=String(g.index),series=history.get(key)||[];series.push({sm:number(g.sm_util_pct??g.gpu_util_pct),mem:number(g.memory_controller_util_pct??g.memory_util_pct),enc:number(g.encoder_util_pct),dec:number(g.decoder_util_pct),temp:number(g.temperature_c),power:pct(number(g.power_draw_w)/Math.max(1,number(g.power_limit_w))*100)});if(series.length>180)series.shift();history.set(key,series);});
  renderTelemetry(gpu.devices);
}

function prepareCanvas(canvas,height){
  const ctx=canvas.getContext("2d");
  const rect=canvas.getBoundingClientRect();
  const w=Math.max(320,Math.floor(rect.width));
  const h=height;
  const ratio=Math.min(2,Math.max(1,window.devicePixelRatio||1));
  const pixelWidth=Math.floor(w*ratio);
  const pixelHeight=Math.floor(h*ratio);
  if(canvas.width!==pixelWidth||canvas.height!==pixelHeight){canvas.width=pixelWidth;canvas.height=pixelHeight;}
  ctx.setTransform(ratio,0,0,ratio,0,0);
  ctx.clearRect(0,0,w,h);
  return {ctx,w,h};
}

function drawLines(canvas,series,definitions,height){
  const {ctx,w,h}=prepareCanvas(canvas,height);
  ctx.strokeStyle="#343a32";
  ctx.fillStyle="#9ca397";
  ctx.font="10px Segoe UI";
  for(let i=0;i<=4;i++){const y=12+(h-28)*i/4;ctx.beginPath();ctx.moveTo(38,y);ctx.lineTo(w-10,y);ctx.stroke();ctx.fillText(`${100-i*25}%`,4,y+3);}
  definitions.forEach(({field,color},line)=>{ctx.strokeStyle=color;ctx.lineWidth=line?1.6:2.4;ctx.beginPath();series.forEach((point,i)=>{const x=38+(w-50)*i/Math.max(1,series.length-1),y=12+(h-28)*(1-pct(point[field])/100);i?ctx.lineTo(x,y):ctx.moveTo(x,y);});ctx.stroke();});
}

function renderTelemetry(devices){
  const utilDefs=[{field:"sm",label:"CUDA / SM",color:"#d9ff43"},{field:"mem",label:"Память",color:"#65b9ff"},{field:"enc",label:"NVENC",color:"#ffbd59"},{field:"dec",label:"NVDEC",color:"#c48cff"}];
  const thermalDefs=[{field:"temp",label:"Температура",color:"#ff7067"},{field:"power",label:"Питание от лимита",color:"#f1f2ed"}];
  $("#gpu-telemetry").innerHTML=devices.map((g)=>`<article class="telemetry-card"><div class="telemetry-head"><h3>GPU ${esc(g.index)} · история нагрузки</h3><span>последние 6 минут</span></div><div class="legend">${utilDefs.map((item)=>`<span><i style="background:${item.color}"></i>${item.label}</span>`).join("")}</div><canvas data-gpu="${esc(g.index)}" data-chart="util"></canvas><div class="legend">${thermalDefs.map((item)=>`<span><i style="background:${item.color}"></i>${item.label}</span>`).join("")}</div><canvas class="thermal" data-gpu="${esc(g.index)}" data-chart="thermal"></canvas></article>`).join("");
  drawTelemetry(devices);
}

function drawTelemetry(devices){
  devices.forEach((g)=>{const series=history.get(String(g.index))||[];const util=document.querySelector(`canvas[data-gpu="${g.index}"][data-chart="util"]`);const thermal=document.querySelector(`canvas[data-gpu="${g.index}"][data-chart="thermal"]`);if(util)drawLines(util,series,[{field:"sm",color:"#d9ff43"},{field:"mem",color:"#65b9ff"},{field:"enc",color:"#ffbd59"},{field:"dec",color:"#c48cff"}],176);if(thermal)drawLines(thermal,series,[{field:"temp",color:"#ff7067"},{field:"power",color:"#f1f2ed"}],88);});
}

function metricCard(title,value,sub,usage=null){return `<article class="card"><h3>${esc(title)}</h3><div class="value">${esc(value)}</div><div class="sub">${esc(sub)}</div>${usage===null?"":`<div class="bar"><i style="width:${pct(usage)}%"></i></div>`}</article>`;}
function renderSystem(system){const c=system.cpu,m=system.memory,d=system.disk,n=system.network,io=system.disk_io;const cores=c.per_core_pct||[];const maxCore=cores.length?Math.max(...cores):0;$("#system").innerHTML=metricCard("CPU",`${c.usage_pct}%`,`${c.physical_cores} ядер · ${c.logical_cores} потоков · пик ядра ${maxCore}%`,c.usage_pct)+metricCard("Оперативная память",bytes(m.used_bytes),`из ${bytes(m.total_bytes)} · свободно ${bytes(m.available_bytes)}`,m.usage_pct)+metricCard("Диск",bytes(d.used_bytes),`из ${bytes(d.total_bytes)} · свободно ${bytes(d.free_bytes)}`,d.usage_pct)+metricCard("Сеть",bytes(n.received_bytes),`получено · отправлено ${bytes(n.sent_bytes)}`)+metricCard("Дисковый I/O",io?bytes(io.read_bytes):"нет данных",io?`прочитано · записано ${bytes(io.write_bytes)}`:"счётчики недоступны")+metricCard("Сервис",duration(system.uptime_seconds),`${system.hostname} · Python ${system.python}`);}
function renderJobs(jobs){$("#jobs").innerHTML=jobs.length?jobs.map((j)=>`<tr><td>${esc(j.filename||j.id)}</td><td>${esc(j.status)}</td><td>${esc(j.stage)}</td><td>${esc(j.progress??0)}%</td><td>${esc(j.completed_pages??0)} / ${esc(j.page_count??0)}</td><td>${j.processing_seconds?`${esc(j.processing_seconds)} сек.`:"—"}</td><td class="error">${esc(j.error||"")}</td></tr>`).join(""):'<tr><td colspan="7">Заданий пока нет</td></tr>';}
function renderProcesses(processes){$("#processes").innerHTML=processes.service_family.length?processes.service_family.map((p)=>`<tr><td>${p.pid}</td><td>${esc(p.name)}</td><td>${esc(p.status)}</td><td>${esc(p.cpu_pct)}%</td><td>${bytes(p.rss_bytes)}</td><td>${p.threads}</td><td>${date(p.started_at)}</td></tr>`).join(""):'<tr><td colspan="7">Процессы сервиса не найдены</td></tr>';$("#top-processes").innerHTML=processes.top_memory.map((p)=>`<tr><td>${p.pid}</td><td>${esc(p.name)}</td><td>${bytes(p.rss_bytes)}</td></tr>`).join("");}
function renderEnvironment(env){$("#environment").innerHTML=Object.entries(env).map(([key,value])=>`<div><b>${esc(key)}</b><code>${esc(value)}</code></div>`).join("");}
function renderLogs(logs){$("#logs").innerHTML=logs.map((log)=>`<details class="log"><summary>${esc(log.name)}<span class="log-meta">${bytes(log.size_bytes)} · ${date(log.updated_at)}</span></summary><pre>${esc((log.tail||[]).join("\n")||log.error||"Журнал пуст")}</pre></details>`).join("");}

async function refresh(){try{const response=await fetch("/api/debug/status",{cache:"no-store"});if(!response.ok)throw new Error(`HTTP ${response.status}`);snapshot=await response.json();$(".live").className="live ok";$("#connection").textContent="Данные поступают";$("#generated").textContent=date(snapshot.generated_at);renderServices(snapshot);renderGpus(snapshot.gpu);renderSystem(snapshot.system);renderJobs(snapshot.jobs);renderProcesses(snapshot.processes);renderEnvironment(snapshot.environment);renderLogs(snapshot.logs);$("#raw-json").textContent=JSON.stringify(snapshot,null,2);}catch(error){$(".live").className="live error";$("#connection").textContent=`Нет данных: ${error.message}`;}}
$("#copy-json").addEventListener("click",async()=>{if(snapshot)await navigator.clipboard.writeText(JSON.stringify(snapshot,null,2));});
window.addEventListener("resize",()=>snapshot&&drawTelemetry(snapshot.gpu.devices));
refresh();setInterval(refresh,2000);
