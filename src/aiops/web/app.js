'use strict';
const icons = {
 dashboard:'<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
 reports:'<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9Z"/><path d="M14 3v6h6M8 13h8M8 17h5"/>',
 collections:'<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v7c0 4 16 4 16 0V5M4 12v7c0 4 16 4 16 0v-7"/>',
 jobs:'<path d="M4 6h12M4 12h16M4 18h9M20 3v6M17 6h6"/>',
 arrow:'<path d="M5 12h14m-5-5 5 5-5 5"/>', calendar:'<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4m10-4v4M3 10h18"/>',
 refresh:'<path d="M20 8a8 8 0 1 0 0 8M20 3v5h-5"/>', warning:'<path d="m12 3 10 18H2Z"/><path d="M12 9v5m0 3h.01"/>',
 check:'<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>', clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
 spark:'<path d="m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5Z"/>', chart:'<path d="M4 3v17h17M8 15V9m5 6V5m5 10v-4"/>',
 search:'<circle cx="10" cy="10" r="6"/><path d="m15 15 5 5"/>'
};
const icon = name => `<svg viewBox="0 0 24 24" aria-hidden="true">${icons[name] || icons.reports}</svg>`;
const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const num = value => Number.isFinite(Number(value)) && value !== null ? Number(value).toLocaleString('ko-KR') : '—';
const kinds = {daily:'일일',weekly:'주간',monthly:'월간'};
const labels = {WARNING:'주의',CRITICAL:'심각',OK:'정상',INFO:'참고',COMPLETED:'분석 완료',PENDING:'대기 중',PREPARED:'입력 준비',RUNNING:'분석 중',FAILED:'실패',TIMEOUT:'시간 초과',CANCELLED:'취소',collected:'수집 완료',partial:'처리 참고',disabled:'비활성',failed:'수집 실패'};
const badge = (value, custom) => `<span class="badge ${esc(String(value || 'unknown').toLowerCase())}">${esc(custom || labels[value] || value || '평가 전')}</span>`;
const stamp = (value, time = true) => {
 if (!value) return '—';
 const date = new Date(value.length === 10 ? value + 'T00:00:00+09:00' : value);
 if (Number.isNaN(date.getTime())) return '—';
 const parts=Object.fromEntries(new Intl.DateTimeFormat('ko-KR', {timeZone:'Asia/Seoul', year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(date).map(part=>[part.type,part.value]));
 return `${parts.year}.${parts.month}.${parts.day}${time?' '+parts.hour+':'+parts.minute:''}`;
};
const dayLabel = value => stamp(value,false);
const period = row => {
 if (!row?.period?.start) return '—';
 if (row.kind === 'daily') return dayLabel(row.period.start);
 const end = new Date(row.period.end + 'T00:00:00+09:00'); end.setTime(end.getTime()-86400000);
 return `${dayLabel(row.period.start)} – ${stamp(end.toISOString(),false)}`;
};
const reportName = row => `${kinds[row.kind] || '운영'} 분석 보고서`;
const reportURL = id => `#report/${encodeURIComponent(id)}`;
const continuationReasons = new Set(['file_record_limit','read_limit','record_limit','run_limit','scan_limit','scan_entry_limit','source_file_limit','scan_timeout','source_timeout','incomplete_line_deferred']);
const routineReasons = new Set(['renamed_file_followed','file_rewritten_or_truncated','scan_cursor_reset','since_unknown_timestamp_retained']);
const warningLabels = {
 file_record_limit:'파일별 처리량을 나눠 다음 실행에서 이어 읽습니다',read_limit:'읽기 한도까지 처리하고 다음 실행에서 이어 읽습니다',record_limit:'기록 수 한도까지 처리하고 다음 실행에서 이어 읽습니다',run_limit:'실행 한도에 따라 다음 수집으로 넘겼습니다',scan_limit:'남은 경로는 다음 실행에서 탐색합니다',scan_entry_limit:'경로 탐색을 나눠 진행합니다',source_file_limit:'파일 탐색을 나눠 진행합니다',scan_depth_limit:'탐색 깊이 제한으로 추가 경로 확인이 필요합니다',scan_timeout:'탐색 시간 한도로 남은 경로는 다음에 확인합니다',source_timeout:'소스 처리 시간이 끝나 다음 실행에서 이어 확인합니다',timeout:'처리 시간 한도에 도달했습니다. 다음 실행 상태를 확인하세요',incomplete_line_deferred:'줄 끝이 아직 완성되지 않아 다음 실행에서 다시 확인합니다',file_rewritten_or_truncated:'로그 교체·크기 변경을 감지해 읽기 위치를 조정했습니다',renamed_file_followed:'이름이 바뀐 로그 파일을 이어 읽었습니다',scan_cursor_reset:'탐색 위치를 다시 설정했습니다',since_unknown_timestamp_retained:'시각 없는 기록도 보존했습니다',initial_history_skipped:'첫 수집에서 과거 일부 기록을 제외했습니다',permission_denied:'로그 읽기 권한을 확인하세요',active_file_missing:'설정된 로그 파일을 찾지 못했습니다',no_matching_files:'설정에 맞는 로그 파일이 없습니다',encoding_replaced:'일부 문자를 대체해 읽었습니다',oversized_line_dropped:'크기 제한을 넘는 기록을 제외했습니다',symlink_excluded:'심볼릭 링크는 읽기 대상에서 제외했습니다',file_disappeared_during_scan:'탐색 중 파일이 사라져 확인이 필요합니다',directory_disappeared_during_scan:'탐색 중 폴더가 사라져 확인이 필요합니다'
};
function collectionState(service) {
 const warnings=service.warnings || [];
 if(service.status==='disabled')return {tone:'disabled',label:'비활성',attention:false};
 if(service.status==='failed')return {tone:'failed',label:'수집 확인 필요',attention:true};
 if(warnings.some(reason=>!continuationReasons.has(reason)&&!routineReasons.has(reason)))return {tone:'partial',label:'수집 참고 사항',attention:true};
 if(warnings.some(reason=>['scan_depth_limit','timeout'].includes(reason)))return {tone:'partial',label:'처리 상태 확인',attention:true};
 if(warnings.includes('incomplete_line_deferred'))return {tone:'continuing',label:'다음 확인 대기',attention:false};
 if(warnings.some(reason=>continuationReasons.has(reason)))return {tone:'continuing',label:'이어서 수집 예정',attention:false};
 if(service.status==='partial')return {tone:'partial',label:'처리 상태 확인',attention:true};
 return {tone:'collected',label:'이번 수집 완료',attention:false};
}
function qualitySummary(row) {
 if(row.coverage_complete)return {text:'수집 기준 충족',detail:'설정된 수집·품질 기준을 충족했습니다.',attention:false};
 const q=row.data_quality || {};
 if(row.kind && row.kind!=='daily' && q.daily_source_policy==='completed_versions_with_late_data_warning' && q.outdated_report_ids?.length)return {text:'일일 보고서 이후 추가 자료 있음',detail:'완료된 일일 보고서를 포함해 집계했습니다. 일부 보고서 생성 후 추가 수집 자료가 있어 그 자료는 이번 집계에 반영되지 않았습니다.',attention:true};
 if(row.kind && row.kind!=='daily')return {text:'하위 보고서 참고 사항',detail:'하위 일일 보고서의 가용 상태와 품질 참고 사항을 확인하세요.',attention:true};
 if(Number(q.expected_slots)>0 && Number(q.observed_slots)<Number(q.expected_slots))return {text:'수집 실행 공백 확인',detail:'관측된 수집 실행 구간이 기대 구간보다 적습니다. 실행 이력을 확인하세요.',attention:true};
 const failures=Object.entries(q.collection_failures || {}).filter(([,count])=>Number(count)>0);
 const actionable=failures.filter(([key])=>!continuationReasons.has(key.split(':').pop())&&!routineReasons.has(key.split(':').pop()));
 const warningChecks=Object.entries(q.collection_warnings || {}).filter(([key,count])=>Number(count)>0&&!continuationReasons.has(key.split(':').pop())&&!routineReasons.has(key.split(':').pop()));
 if(actionable.length || warningChecks.length)return {text:'수집 확인 사항 있음',detail:'서비스별 읽기 실패 또는 별도 확인이 필요한 기록이 있습니다. 상세 항목을 확인하세요.',attention:true};
 if(q.unassigned_timestamp_events || q.unclassified_level_events || q.encoding_error_events || q.excluded_by_collection_time_filter || q.legacy_metrics_batches)return {text:'데이터 품질 참고 사항',detail:'시각·수준 인식, 인코딩, 필터 또는 이전 지표 형식의 제한이 있습니다. 수집 실행 공백과는 별개입니다.',attention:true};
 if(failures.length || Object.keys(q.collection_warnings || {}).length)return {text:'분할 처리 · 대기 기록 있음',detail:'처리 한도나 미완성 기록으로 다음 실행에 이어 확인한 항목이 있습니다. 이 표시만으로 데이터 유실을 뜻하지 않으며, 후속 처리 완료를 보장하지 않습니다.',attention:false};
 return {text:'서비스별 처리 상태 참고',detail:'엄격한 수집·품질 기준의 참고 사항이 있습니다. 이 표시만으로 데이터 유실을 뜻하지 않습니다.',attention:false};
}
const qualityText = row => qualitySummary(row).text;
function qualityDetails(row) {
 const q=row.data_quality || {};
 const entries=[['collection_failures','서비스별 처리 이력'],['collection_warnings','서비스별 참고 이력']];
 return entries.map(([key,title])=>Object.keys(q[key] || {}).length?`<details class="quality-explanation"><summary>${title}</summary><ul>${Object.entries(q[key]).map(([name,count])=>{const parts=name.split(':');const reason=parts.pop();return `<li><strong>${esc(parts.join(':'))}</strong>: ${esc(warningLabels[reason] || '추가 확인 항목: '+reason)} (${num(count)}회)</li>`;}).join('')}</ul></details>`:'').join('')+`<div class="service-message">시각 미배정 ${num(q.unassigned_timestamp_events || 0)}건 · 수준 미인식 ${num(q.unclassified_level_events || 0)}건 · 인코딩 오류 ${num(q.encoding_error_events || 0)}건</div>`;
}

const empty = (title, description, className='') => `<div class="empty ${className}">${icon('reports')}<strong>${esc(title)}</strong><p>${esc(description)}</p></div>`;
const more = (href, text='전체 보기') => `<a class="text-link" href="${esc(href)}">${esc(text)} ${icon('arrow')}</a>`;
let revision=0;
const content=document.getElementById('content');
const state = {tab:'dashboard'};

async function api(path) {
 const controller = new AbortController(); const timer=setTimeout(()=>controller.abort(),12000);
 try {
  const response=await fetch('/read/'+path, {signal:controller.signal,cache:'no-store'});
  if(response.status===401){const data=await response.clone().json().catch(()=>({}));if(data.error==='login_required'){stopLiveLogs();location.replace('/login'+location.hash);throw new Error('login_required');}}
  if (!response.ok) { let code; try { code=(await response.json()).error; } catch { code='api_unavailable'; } throw new Error(code); }
  return await response.json();
 } finally { clearTimeout(timer); }
}
function connection(online) {
 const element=document.getElementById('connection');
 element.className='connection '+(online?'online':'offline'); element.innerHTML=`<i></i>${online?'API 연결됨':'연결 확인 필요'}`;
}
function head(title, subtitle, eyebrow='OPERATIONS OVERVIEW', trailing='') {
 const today = new Intl.DateTimeFormat('ko-KR',{timeZone:'Asia/Seoul',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
 return `<section class="page-head"><div><div class="eyebrow">${eyebrow}</div><h1>${esc(title)}</h1><p>${esc(subtitle)}</p></div><div class="head-actions">${trailing || `<span class="date-chip">${icon('calendar')}${esc(today)}</span>`}<button class="button" id="refresh">${icon('refresh')}새로고침</button></div></section>`;
}
function reportRows(rows) {
 return rows.map(row=>`<tr><td><div class="report-cell"><span class="type-icon">${icon('reports')}</span><div><a class="row-title" href="${reportURL(row.report_id)}">${esc(period(row))} ${esc(reportName(row))}</a><span class="row-sub">${esc(row.summary || row.report_id)}</span></div></div></td><td><span class="kind">${esc(kinds[row.kind])}</span></td><td>${badge(row.severity)}</td><td>${badge(row.status)}</td><td><span class="coverage-mini"><i class="coverage-dot ${row.coverage_complete?'complete':''}"></i>${esc(qualityText(row))}</span></td><td class="numeric small">${esc(stamp(row.completed_at || row.created_at))}</td><td><a class="text-link" href="${reportURL(row.report_id)}" aria-label="${esc(row.report_id)} 상세 보기">${icon('arrow')}</a></td></tr>`).join('');
}
function reportTable(rows) {
 return rows.length ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>보고서</th><th>유형</th><th>위험도</th><th>분석 상태</th><th>데이터 품질</th><th>생성 시각 · KST</th><th></th></tr></thead><tbody>${reportRows(rows)}</tbody></table></div>` : empty('아직 보고서가 없습니다','분석이 진행되면 이곳에서 일일·주간·월간 결과를 확인할 수 있습니다.');
}
function pager(data) {
 const pages=Math.max(1,Math.ceil(data.total/data.page_size));
 return `<div class="table-foot"><span>전체 ${num(data.total)}개</span><div class="pagination"><button class="button page-button" data-page="${data.page-1}" ${data.page<=1?'disabled':''}>이전</button><span>${data.page} / ${pages}</span><button class="button page-button" data-page="${data.page+1}" ${data.page>=pages?'disabled':''}>다음</button></div></div>`;
}
function bindPages() {
 document.querySelectorAll('.page-button').forEach(button=>button.addEventListener('click',()=>{
  const [base,query='']=location.hash.slice(1).split('?'); const values=new URLSearchParams(query);
  values.set('page',button.dataset.page); location.hash=base+'?'+values;
 }));
}
function trend(rows) {
 if (!rows.length) return empty('추이를 기다리고 있습니다','일일 보고서가 쌓이면 날짜별 수집 이벤트를 확인할 수 있습니다.','chart-empty');
 const byDay=new Map(rows.map(row=>[row.period.start,row]));
 const anchor=new Date(rows[0].period.start+'T00:00:00Z');
 const days=Array.from({length:7},(_,i)=>{const date=new Date(anchor);date.setUTCDate(date.getUTCDate()-(6-i));return date.toISOString().slice(0,10);});
 const values=days.map(day=>byDay.has(day)?Number(byDay.get(day).totals?.events || 0):null);
 const max=Math.max(...values.filter(v=>v!==null),1);
 return `<div class="chart"><div class="chart-body"><div class="chart-y"><span>${num(max)}</span><span>${num(Math.round(max*2/3))}</span><span>${num(Math.round(max/3))}</span><span>0</span></div><div class="chart-plot">${days.map((day,index)=>{
  const value=values[index];const row=byDay.get(day);const title=`${day} · ${value===null?'보고서 없음':num(value)+'건 · '+qualityText(row)}`;
  return `<div class="bar-column" title="${esc(title)}"><div class="bar-slot"><div class="bar ${index===6?'latest':''} ${value===null?'missing':''}" style="height:${value===null?2:Math.max(2,value/max*100)}%" role="img" aria-label="${esc(title)}"></div></div><span class="bar-label">${day.slice(5).replace('-','.')}</span></div>`;
 }).join('')}</div></div></div>`;
}
async function dashboard(ticket) {
 const [overview, recent, daily, pending, batch]=await Promise.all([api('status'),api('reports?page_size=5'),api('reports?type=daily&status=COMPLETED&page_size=14'),api('jobs?status=PENDING&page_size=1'),api('collections?page_size=1')]);
 if(ticket!==revision)return;
 const latest=recent.items.find(r=>r.status==='COMPLETED') || daily.items[0];
 const lastDaily=daily.items[0]; const quality=lastDaily?.data_quality || {};
 const observed=quality.observed_slots; const expected=quality.expected_slots;
 const lastBatch=batch.items[0];const coverage=lastBatch?.coverage || {};
 const active=Object.values(coverage).filter(s=>s.status!=='disabled');
 const done=active.filter(s=>s.status==='collected').length;
 content.innerHTML=head('운영 대시보드','서비스의 상태와 분석 결과를 한눈에 확인하세요.')+`
 ${lastDaily&&!lastDaily.coverage_complete?`<aside class="coverage-banner ${qualitySummary(lastDaily).attention?'':'coverage-info'}" aria-label="수집 처리 안내"><span class="coverage-banner-icon">${icon('warning')}</span><div><strong>${esc(qualityText(lastDaily))}</strong><p>${esc(dayLabel(lastDaily.period.start))} · 정기 수집 ${num(observed)} / ${num(expected)} 구간. ${esc(qualitySummary(lastDaily).detail)}</p></div><a href="${reportURL(lastDaily.report_id)}">수집 근거 확인 ${icon('arrow')}</a></aside>`:''}
 <section class="kpi-grid" aria-label="주요 현황">
 <article class="kpi"><div class="kpi-label">${icon('warning')}최근 분석 위험도</div><div class="kpi-value ${latest?.severity==='WARNING'?'warn':latest?.severity==='CRITICAL'?'danger':latest?.severity?'green':''}">${esc(labels[latest?.severity] || '평가 전')}</div><div class="kpi-foot">${latest?esc(period(latest))+' · '+esc(kinds[latest.kind])+' 분석':'완료된 분석을 기다리고 있습니다'}</div></article>
 <article class="kpi"><div class="kpi-label">${icon('collections')}일일 수집 이벤트</div><div class="kpi-value">${num(lastDaily?.totals?.events)}<small>건</small></div><div class="kpi-foot">${lastDaily?esc(dayLabel(lastDaily.period.start))+' 보고서 기준':'일일 보고서 기준'}</div><div class="kpi-deco" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></div></article>
 <article class="kpi"><div class="kpi-label">${icon('check')}수집 실행 구간</div><div class="kpi-value purple">${num(observed)}<small>/ ${num(expected)}</small></div><div class="kpi-foot">${lastDaily?esc(dayLabel(lastDaily.period.start))+' · '+esc(qualityText(lastDaily)):'일일 보고서 생성 후 확인 가능'}</div></article>
 <article class="kpi"><div class="kpi-label">${icon('clock')}분석 대기 작업</div><div class="kpi-value">${num(pending.total)}<small>개</small></div><div class="kpi-foot">최근 수집 ${lastBatch?esc(stamp(lastBatch.collected_at)):'기록 없음'}</div></article>
 </section>
 <div class="dashboard-grid"><section class="panel"><div class="panel-heading"><h2>일일 수집 추이<span class="sub">최근 일일 보고서의 관측 이벤트 수 · 누락일은 집계하지 않음</span></h2><span class="chart-legend"><i class="legend-dot"></i>수집 이벤트</span></div>${trend(daily.items)}</section>
 <section class="panel summary-panel"><div class="panel-heading"><h2>최근 분석 인사이트</h2>${latest?more(reportURL(latest.report_id),'보고서 보기'):''}</div>${latest?`<div class="summary-content"><div class="summary-title">${icon('spark')}AI 분석 요약 ${badge(latest.severity)}</div><p>${esc(latest.summary || '분석 요약이 없습니다.')}</p><div class="summary-meta"><span>${esc(period(latest))}</span><i class="dot"></i><span>${esc(latest.model || '기본 모델')}</span></div></div>`:empty('분석 결과를 기다리고 있습니다','완료된 보고서의 주요 내용을 이곳에 표시합니다.','chart-empty')}</section></div>
 <section class="panel table-section"><div class="panel-heading"><h2>최근 보고서<span class="sub">기간별 최신 수정본을 보여드립니다.</span></h2>${more('#reports')}</div>${reportTable(recent.items)}<div class="table-foot"><span>일일 · 주간 · 월간 분석 보고서</span><span>${lastBatch?`최근 배치: ${num(done)} / ${num(active.length)}개 소스 수집 완료`:'수집 배치 없음'}</span></div></section>`;
 bindCommon(); connection(overview.database?.status==='ready');
}
function option(value,label,current) {return `<option value="${esc(value)}" ${value===current?'selected':''}>${esc(label)}</option>`;}
async function reportsPage(query,ticket) {
 const filters=new URLSearchParams(query);
 const kind=Object.hasOwn(kinds,filters.get('type'))?filters.get('type'):'daily';
 filters.set('type',kind);const params=new URLSearchParams(filters);params.set('page_size','12');
 const data=await api('reports?'+params);if(ticket!==revision)return;
 content.innerHTML=head('분석 보고서','기간별 분석 결과와 발견 사항을 확인하세요.','ANALYSIS REPORTS')+`
 <nav class="report-type-tabs" aria-label="보고서 유형">${Object.entries(kinds).map(([key,label])=>{const values=new URLSearchParams(filters);values.set('type',key);values.delete('page');return `<a href="#reports?${esc(values.toString())}" ${key===kind?'aria-current="page"':''}>${esc(label)}</a>`;}).join('')}</nav>
 <form id="report-filters" class="filterbar"><input type="hidden" name="type" value="${esc(kind)}">
 <label class="field"><span>위험도</span><select name="severity">${option('','전체 위험도',filters.get('severity')||'')}${['CRITICAL','WARNING','INFO','OK'].map(key=>option(key,labels[key],filters.get('severity'))).join('')}</select></label>
 <label class="field"><span>분석 상태</span><select name="status">${option('','전체 상태',filters.get('status')||'')}${['COMPLETED','RUNNING','PREPARED','FAILED','CANCELLED'].map(key=>option(key,labels[key],filters.get('status'))).join('')}</select></label>
 <label class="field"><span>분석 시작일 · 이후</span><input type="date" name="start" value="${esc(filters.get('start')||'')}"></label><label class="field"><span>분석 시작일 · 이전</span><input type="date" name="end" value="${esc(filters.get('end')||'')}"></label>
 <label class="checkbox"><input type="checkbox" name="history" value="true" ${filters.get('history')==='true'?'checked':''}>이전 수정본 포함</label><button class="button" type="submit">${icon('search')}조회</button></form>
 <p class="result-count">${num(data.total)}개의 ${esc(kinds[kind])} 보고서 · 분석 기간 최신순 ${filters.get('history')==='true'?'· 전체 수정본':'· 기간별 최신 수정본'}</p><section class="panel">${reportTable(data.items)}${pager(data)}</section>`;
 document.getElementById('report-filters').addEventListener('submit',event=>{
  event.preventDefault();const values=new URLSearchParams();for(const [key,value] of new FormData(event.currentTarget)){if(value)values.set(key,value);}
  if(values.get('start')&&values.get('end')&&values.get('start')>values.get('end')){showToast('시작일이 종료일보다 늦습니다.');return;}
  const target='#reports?'+values;if(location.hash===target)render();else location.hash=target;
 });bindCommon();bindPages();connection(true);
}
function metadata(entries) {return `<dl class="metadata">${entries.map(([label,value])=>`<div><dt>${esc(label)}</dt><dd>${value}</dd></div>`).join('')}</dl>`;}
function evidenceBody(entry) {
 if(!entry)return '원문은 이 보고서 입력에 포함되어 있지 않습니다.';
 if(entry.message)return (entry.service?`[${entry.service}] `:'')+(entry.timestamp?stamp(entry.timestamp)+' KST\n':'')+entry.message;
 if(entry.report_id)return entry.summary+'\n\n'+(entry.findings || []).map(finding=>typeof finding==='string'?finding:finding.issue).join('\n');
 if(entry.samples!==undefined)return `${entry.service || ''} · ${entry.name || entry.metric || '시스템 지표'}\n표본 ${num(entry.samples)}개 · 최소 ${num(entry.min)} · 최대 ${num(entry.max)} · 평균 ${num(entry.mean)}`;
 return JSON.stringify(entry,null,2);
}
function evidenceDisplay(id, data) {
 const entry=data.evidence?.[id];
 const link=entry?.report_id?`<a class="text-link" href="${reportURL(entry.report_id)}">하위 보고서 보기 ${icon('arrow')}</a>`:'';
 return `<details class="evidence"><summary>${esc(id)}</summary><pre>${esc(evidenceBody(entry))}</pre>${link}</details>`;
}
function allEvidence(data) {
 const entries=new Map(Object.entries(data.evidence || {}));
 const report=data.result?.report;
 for(const section of [report,report?.incident_analysis,report?.performance_analysis]){
  for(const finding of section?.findings || [])for(const id of finding.evidence_ids || []){
   if(!entries.has(id))entries.set(id,null);
  }
 }
 const blocks=[];
 if(entries.size){
  blocks.push('=== 보고서 근거 ===');
  for(const [id,entry] of entries){
   const context=[entry?.file,entry?.timestamp].filter(Boolean).join(' · ');
   blocks.push(`[${id}]${context?'\n'+context:''}\n${evidenceBody(entry)}`);
  }
 }
 for(const item of data.investigations || []){
  const observations=item.input?.observations || [];
  if(!observations.length)continue;
  blocks.push(`=== 심화 조사 근거 · ${item.investigation_id || item.job_id || item.started_at || '조사'} · ${stamp(item.started_at)} KST ===`);
  for(const observation of observations){
   blocks.push(`[${observation.observation_id}]\n${JSON.stringify(observation,null,2)}`);
  }
 }
 return `<section class="panel all-evidence-panel" id="all-evidence"><div class="panel-heading"><h2>전체 근거 모아보기<span class="sub">이 보고서와 연결된 심화 조사에 포함된 근거입니다. 전체 원본 로그는 아닙니다.</span></h2></div>${blocks.length?`<details class="all-evidence"><summary>전체 근거 펼치기 · 한 번에 드래그해서 읽거나 복사할 수 있습니다</summary><pre tabindex="0" aria-label="전체 근거 텍스트">${esc(blocks.join('\n\n────────────────────────────────\n\n'))}</pre></details>`:empty('모아볼 근거가 없습니다','보고서 입력에 포함된 근거가 있으면 이곳에 표시합니다.')}</section>`;
}
function nextMemory(data) {
 const memory=data.next_memory;
 if(!memory)return '';
 const fields=['rss','heapTotal','arrayBuffers','rssBytes','anonymousBytes','privateDirtyBytes','swapBytes','eventLoopP99Ms'];
 const runs=memory.processes.map(run=>{
  const drop=run.array_buffers_drop;
  const allocator=run.last?.native?.allocator;
  const title=`PID ${num(run.pid)}${allocator?' · '+esc(allocator):''} · ${stamp(run.first.at)}부터 ${num(run.samples)}개 표본`;
  if(drop?.status!=='compared'){
   return `<p class="section-unavailable">${title} · ${drop?'조건에 맞는 두 시점이 없어 비교할 수 없습니다.':'이 보고서에는 비교 결과가 없습니다.'}</p>`;
  }
  const {before,after,delta}=drop;
  const metrics=before.allocator==='jemalloc' && after.allocator==='jemalloc'
   ? fields : [...fields,'freeBytes','mmapBytes'];
  const rows=metrics.map(field=>{
   if(!(field in delta))return '';
   const change=delta[field];
   const label=field==='rssBytes'?'smaps.rssBytes':field;
   return `<tr><td>${label}</td><td>${num(before[field])}</td><td>${num(after[field])}</td><td>${change>0?'+':''}${num(change)}</td></tr>`;
  }).join('');
  const header=(label,point)=>`<th>${label} · ${stamp(point.at)}<br>${esc(point.event_id)}</th>`;
  const swap=delta.swapBytes===null?'swapBytes 변화는 확인할 수 없습니다.':
   delta.swapBytes===0?'swapBytes는 유지됐습니다.':`swapBytes는 ${num(Math.abs(delta.swapBytes))}바이트 ${delta.swapBytes>0?'증가':'감소'}했습니다.`;
  const note=drop.possible_glibc_retention?
   `<p class="no-data-note">freeBytes가 늘고 anonymousBytes가 유지돼 glibc가 해제된 공간을 계속 보유했을 가능성이 있습니다. ${swap} 빈 공간 전체가 RAM에 남았는지는 확인할 수 없습니다.</p>`:'';
  return `<div class="table-wrap"><table class="data-table">
   <caption class="table-foot">${title}</caption>
   <thead><tr><th>항목</th>${header('전',before)}${header('후',after)}<th>증감량</th></tr></thead>
   <tbody>${rows}</tbody></table></div>${note}`;
 }).join('');
 return `<section class="panel table-section">
  <div class="panel-heading"><h2>Next.js 메모리 비교<span class="sub">실행 구간별로 활성 요청이 없는 두 시점 사이의 최대 arrayBuffers 감소를 비교합니다. 한국 시간 · 메모리 단위는 바이트 · 이벤트 루프 지연 p99는 ms · —는 미측정</span></h2></div>
  ${runs || '<p class="section-unavailable">비교할 수 있는 표본이 없습니다.</p>'}
  ${memory.invalid_events || memory.omitted_processes?`<p class="no-data-note">형식 오류 ${num(memory.invalid_events)}건 · 생략된 실행 구간 ${num(memory.omitted_processes)}개</p>`:''}
 </section>`;
}
function scheduledHealth(data) {
 const summary=data.scheduled_health_probes;
 if(!summary)return '';
 if(summary.status!=='observed')return `<section class="panel"><div class="panel-heading"><h2>정기 서비스 응답 점검</h2></div><p class="section-unavailable">응답시간 측정 데이터를 조회하지 못했습니다. 서비스 DB 연결·읽기 권한·시각 컬럼을 확인하세요.</p></section>`;
 const ms=value=>value===null||value===undefined?'—':num(Math.round(value*100)/100)+' ms';
 return `<section class="panel"><div class="panel-heading"><h2>정기 서비스 응답 점검<span class="sub">5분 주기 /health HTTPS 측정 · 한국 시간 기준 · 사용자 전체 요청의 성능과는 다릅니다.</span></h2></div><div class="table-wrap"><table class="data-table"><thead><tr><th>서비스</th><th>관측 구간</th><th>유효 표본</th><th>측정 실패</th><th>평균</th><th>최대</th><th>p95</th><th>p99</th><th>전날 평균</th></tr></thead><tbody>${summary.services.map(service=>{const c=service.current;return `<tr><td>${esc(service.service)}</td><td>${num(c.observed_slots)} / ${num(c.expected_slots)}</td><td>${num(c.samples)}</td><td>${num(c.failed_measurements)}</td><td>${ms(c.mean_ms)}</td><td>${ms(c.max_ms)}</td><td>${ms(c.p95_ms)}</td><td>${ms(c.p99_ms)}</td><td>${ms(service.previous_day?.mean_ms)}</td></tr>`;}).join('')}</tbody></table></div><p class="section-unavailable">누락 구간은 정상으로 간주하지 않습니다. 측정 실패는 요청 예외에 의한 NULL 기록이며, HTTP 상태 코드는 저장되지 않아 오류율을 계산하지 않습니다.</p></section>`;
}
function specialistSection(key,title,data) {
 const section=data.result?.report?.[key];
 if(!section){
  const message=data.result?'이전 형식의 보고서입니다. 이 구역은 확장된 일일 점검 결과부터 표시됩니다.':'아직 완료된 분석 결과가 없습니다. 분석이 완료되면 이 구역에 표시됩니다.';
  return `<section class="panel specialist-panel" id="${esc(key)}"><div class="panel-heading"><h2>${esc(title)}</h2></div><div class="section-unavailable">${esc(message)}</div></section>`;
 }
 const status={ISSUES_OBSERVED:['warning','문제 관측'],NO_ISSUES_OBSERVED:['collected','관측된 문제 없음'],INSUFFICIENT_DATA:['unknown','판단 근거 부족']}[section.status] || ['unknown','판단 근거 부족'];
 return `<section class="panel specialist-panel" id="${esc(key)}"><div class="panel-heading"><h2>${esc(title)}<span class="sub">${key==='incident_analysis'?'오류 흐름 · 원인 후보 · 영향과 복구 근거':'응답 지연 · 자원 지표 · 병목 근거'}</span></h2>${badge(status[0],status[1])}</div><p class="specialist-summary">${esc(section.summary)}</p>${section.findings.map((finding,index)=>`<article class="finding"><div class="finding-head"><span class="finding-index">${String(index+1).padStart(2,'0')}</span><h3>${esc(finding.issue)}</h3></div><div class="finding-body"><h4>원인 가설</h4><p>${esc(finding.hypothesis)}</p><h4>확인 권고</h4><ul>${finding.recommended_checks.map(check=>`<li>${esc(check)}</li>`).join('')}</ul><h4>분석 근거 · 펼쳐서 보기</h4>${finding.evidence_ids.map(eid=>evidenceDisplay(eid,data)).join('')}</div></article>`).join('')}${section.limitations.length?`<div class="specialist-limitations"><h3>판단 한계</h3><ul>${section.limitations.map(line=>`<li>${esc(line)}</li>`).join('')}</ul></div>`:''}</section>`;
}
function operatorHandoff(guide) {
 const handoff=guide.operator_handoff;
 if(!handoff)return '<div class="section-unavailable">이전 형식의 조사입니다. 새 조사부터 우선 행동과 판단 기준을 표시합니다.</div>';
 const urgency={ACT_NOW:['warning','지금 확인'],OBSERVE:['continuing','경과 관찰'],CHECK_ON_RECURRENCE:['continuing','재발 시 확인'],NEEDS_REVIEW:['partial','운영자 판단 필요']}[handoff.urgency] || ['partial','운영자 판단 필요'];
 return `<section class="operator-handoff"><div class="handoff-heading"><h3>지금 할 일</h3>${badge(urgency[0],urgency[1])}</div><p>${esc(handoff.reason)}</p><ol>${handoff.first_actions.map(action=>`<li><strong>${esc(action.action)}</strong><p>${esc(action.reason)}</p><dl><dt>결과에 따른 판단</dt><dd>${esc(action.decision)}</dd><dt>점검 완료 기준</dt><dd>${esc(action.done_when)}</dd></dl><span class="small">근거: ${action.evidence_ids.map(esc).join(' · ')}</span></li>`).join('')}</ol>${handoff.unresolved.length?`<details><summary>아직 확인되지 않은 사항 ${num(handoff.unresolved.length)}개</summary><ul>${handoff.unresolved.map(line=>`<li>${esc(line)}</li>`).join('')}</ul></details>`:''}</section>`;
}
function probeExecution(input) {
 const executions=input.probe_execution || [];
 const names={incident_logs:'사건 시각 원본 로그 대조',source_code:'등록된 소스 코드 대조',historical_logs:'과거 로그 구간 조회',recent_logs:'최신 로그 확인',system_metrics:'현재 시스템 지표',docker_metrics:'컨테이너 상태·지표',database_statistics:'AIOps DB 통계',process_summary:'프로세스 요약'};
 const statuses={observed:'조회됨',partial:'제한된 범위 조회',unavailable:'조회 불가'};
 if(!input.investigation_plan)return '';
 return `<details class="probe-execution"><summary>자동 추가 조회 ${num(executions.length)}개 · 조치 실행 없음</summary><p>${esc(input.investigation_plan.summary)}</p>${executions.length?`<ul>${executions.map(check=>`<li><strong>${esc(names[check.probe] || check.probe)}</strong> · ${esc(check.service)} · ${esc(statuses[check.status] || check.status)}<span class="row-sub">${esc(stamp(check.started_at))} · 근거 ${esc(check.observation_id)}</span></li>`).join('')}</ul>`:'<p>추가 도구 조회가 선택되지 않았거나 아직 실행되지 않았습니다.</p>'}<p>조회됨은 서비스 정상·원인 확정을 뜻하지 않습니다. 권한·범위·시간 한도에 따른 제한은 상세 근거에서 확인하세요.</p></details>`;
}
function automaticReview(guide) {
 const findings=(guide.findings || []).filter(item=>item.automatic_review);
 if(!findings.length)return '';
 const required=findings.filter(item=>item.automatic_review.requires_operator_review);
 const other=findings.filter(item=>!item.automatic_review.requires_operator_review);
 const labels={evidence_found:'근거 확인',hypothesis_only:'가설 유지',insufficient_data:'자료 부족'};
 const card=item=>{const review=item.automatic_review;return `<article class="automatic-review-card"><h4>${esc(item.issue)}</h4><p><strong>${esc(labels[review.status] || review.status)}</strong> · ${esc(review.reason)}</p><p>${esc(review.observed_outcome)}</p>${review.remaining_questions.length?`<p class="small">남은 확인: ${review.remaining_questions.map(esc).join(' · ')}</p>`:''}<p class="small">근거: ${item.evidence_ids.map(esc).join(' · ')}</p></article>`;};
 return `<section class="automatic-review"><h3>사건별 자동 조사</h3><p>운영자 확인 필요 ${num(required.length)}개 · 나머지 ${num(other.length)}개. 자동 조사는 AI 해석이며 사람의 평가와 구분합니다. 모든 항목을 수동 평가할 필요는 없습니다.</p>${required.length?`<h4>우선 확인할 항목</h4>${required.map(card).join('')}`:'<p>자동 조사에서 우선 수동 확인 대상으로 지정한 항목은 없습니다. 서비스 정상이나 원인 확정을 뜻하지 않습니다.</p>'}${other.length?`<details><summary>그 외 조사 결과 ${num(other.length)}개</summary>${other.map(card).join('')}</details>`:''}</section>`;
}

function investigationSection(data) {
 const items=data.investigations || [];
 return `<section class="panel specialist-panel" id="investigation"><div class="panel-heading"><h2>심화 조사 · 대응 가이드<span class="sub">자동으로 조회한 근거를 바탕으로 우선 행동을 안내합니다. 실제 조치는 운영자가 결정합니다.</span></h2></div>${items.length?items.map(item=>{
 const guide=item.result?.report;
 const input=item.input || {};
 const observations=input.observations || [];
 const observationMap=Object.fromEntries(observations.map(obs=>[obs.observation_id,obs]));
 const stage={planning:'추가 조회 계획 중',additional_probes:'읽기 전용 추가 조회 중',operator_handoff:'결과 해석 · 대응안 작성 중'}[input.stage];
 return `<article class="investigation-run"><div class="investigation-meta">${badge(item.status)}<span>조사 시작 ${esc(stamp(item.started_at))}</span><span>완료 ${esc(stamp(item.finished_at))}</span><span>시도 ${num(item.attempt_count)} / ${num(item.max_attempts)}</span></div>${guide?`${automaticReview(guide)}${operatorHandoff(guide)}<p class="specialist-summary">${esc(guide.summary)}</p>${probeExecution(input)}<details class="investigation-details"><summary>상세 원인 · 대응 선택지 · 근거 보기</summary>${guide.findings.map(issue=>`<div class="finding"><h3>${esc(issue.issue)}</h3><div class="finding-body"><h4>당시 증거</h4><p>${esc(issue.historical_evidence)}</p><h4>조사 시점의 관측</h4><p>${esc(issue.current_observation)}</p><h4>판단과 남은 가설</h4><p>${esc(issue.assessment)}</p><h4>대응 선택지 · 운영자 검토 후 실행</h4>${issue.responses.map(response=>`<div class="response-guide"><strong>${esc(response.action)}</strong><dl><dt>적용 조건</dt><dd>${esc(response.condition)}</dd><dt>기대 효과</dt><dd>${esc(response.expected_effect || '이전 조사에는 별도 기대 효과가 없습니다.')}</dd><dt>실행 전 확인</dt><dd>${(response.pre_checks || []).map(esc).join(' · ') || '상세 조건 확인'}</dd><dt>예상 부작용</dt><dd>${(response.side_effects || []).map(esc).join(' · ') || esc(response.risk)}</dd><dt>위험 · 영향</dt><dd>${esc(response.risk)}</dd><dt>복구 확인</dt><dd>${esc(response.verification)}</dd><dt>되돌리기</dt><dd>${esc(response.rollback)}</dd></dl></div>`).join('')}<details class="remaining-checks"><summary>추가 수동 확인 절차 · 자동 조회로 확인하지 못한 항목</summary><ol>${issue.checks.map(check=>`<li><strong>${esc(check.purpose)}</strong><pre class="investigation-command">${esc(check.command)}</pre><p>해석: ${esc(check.interpretation)}</p><p>다음 확인: ${esc(check.next_step)}</p></li>`).join('')}</ol></details><h4>재발 시 확보할 자료</h4><ul>${issue.capture_on_recurrence.map(line=>`<li>${esc(line)}</li>`).join('')}</ul><h4>근거</h4>${issue.evidence_ids.map(id=>observationMap[id]?`<details class="evidence"><summary>${esc(id)} · ${esc(observationMap[id].service)} · ${esc(stamp(observationMap[id].started_at))}</summary><pre>${esc(JSON.stringify(observationMap[id],null,2))}</pre></details>`:`<span class="small">${esc(id)} · 원본 일일 보고서</span>`).join('')}</div></div>`).join('')}<div class="specialist-limitations"><h3>조사 한계</h3><ul>${[...(input.limitations || []),...guide.limitations].map(line=>`<li>${esc(line)}</li>`).join('')}</ul></div></details>`:`<div class="section-unavailable">${item.error?'조사를 완료하지 못했습니다. 오류: '+esc(item.error):stage || '심화 조사가 접수되었거나 진행 중입니다.'}</div>${probeExecution(input)}`}</article>`;
 }).join(''):'<div class="section-unavailable">연결된 심화 조사가 없습니다. 일일 분석 완료 후 Airflow에서 별도 단계로 요청합니다.</div>'}</section>`;
}
function evaluationRollup(data) {
 const value=data.operator_evaluations;if(!value)return '';
 const counts=value.verdict_counts || {},useful=value.usefulness_counts || {};
 const status=value.status==='unavailable'?'평가 자료 조회 불가':value.evaluated_findings?'운영자 평가 집계':'평가 자료 없음';
 return `<section class="panel" id="evaluation-rollup"><div class="panel-heading"><h2>분석 품질 검토<span class="sub">${esc(status)} · 보고서 준비 시점에 저장한 평가 기준</span></h2></div><div class="evaluation-summary"><p>평가 ${num(value.evaluated_findings)} / 발견 사항 ${num(value.total_findings)} · 평가 비율 ${value.evaluation_coverage_percent===null?'—':num(value.evaluation_coverage_percent)+'%'}</p><p>맞음 ${num(counts.correct)} · 일부 맞음 ${num(counts.partial)} · 틀림 ${num(counts.incorrect)} · 아직 미확인 ${num(counts.unconfirmed)} · 미평가 ${num(value.unevaluated_findings)}</p><p>도움 됨 ${num(useful.helpful)} · 보통 ${num(useful.neutral)} · 도움 안 됨 ${num(useful.unhelpful)}</p><p>미확인·미평가는 오답이 아닙니다. 항목별 평가는 같은 사건을 중복 포함할 수 있어 장애 건수나 전체 진단 정확도를 뜻하지 않습니다. 표본 수와 평가 비율만으로 추세를 확정하지 않습니다.</p>${value.omitted_details?`<p>입력 크기 제한으로 평가 상세 ${num(value.omitted_details)}건을 생략했습니다. 집계에는 포함되어 있습니다.</p>`:''}</div>${(value.items || []).map(item=>`<details class="evaluation-item"><summary>${esc(verdictLabels[item.verdict])} · ${esc(item.finding_snapshot.issue)}</summary><p><a class="text-link" href="${reportURL(item.report_id)}">${esc(item.report_id)}</a> · 평가 수정 ${num(item.revision)} · ${esc(stamp(item.evaluated_at))} KST</p><h4>운영자 확인 결과</h4><p>${esc(item.actual_result || '기록 없음')}</p><h4>확인 근거</h4><p>${esc(item.evidence || '기록 없음')}</p></details>`).join('')}</section>`;
}

const verdictLabels={correct:'맞음',partial:'일부 맞음',incorrect:'틀림',unconfirmed:'아직 미확인'};
const usefulnessLabels={helpful:'도움 됨',neutral:'보통',unhelpful:'도움 안 됨'};
async function loadEvaluations(reportId,ticket) {
 const panel=document.getElementById('report-evaluations');if(!panel)return;
 try{
  const data=await api('reports/'+encodeURIComponent(reportId)+'/evaluations');
  if(ticket!==revision||!panel.isConnected)return;
  const counts={};for(const item of data.items){const value=item.latest?.verdict || 'unrated';counts[value]=(counts[value]||0)+1;}
  panel.innerHTML=`<div class="panel-heading"><h2>분석 결과 평가<span class="sub">필요한 항목만 선택적으로 평가하세요. 자동 조사 결과는 사람의 평가로 저장되지 않으며, 미확인은 오답으로 집계하지 않습니다.</span></h2></div><p class="evaluation-summary">미평가 ${counts.unrated||0} · 맞음 ${counts.correct||0} · 일부 맞음 ${counts.partial||0} · 틀림 ${counts.incorrect||0} · 미확인 ${counts.unconfirmed||0}</p>`+data.items.map((item,index)=>{
   const latest=item.latest || {};
   const options=(values,selected)=>Object.entries(values).map(([value,label])=>`<option value="${esc(value)}" ${selected===value?'selected':''}>${esc(label)}</option>`).join('');
   return `<details class="evaluation-item"><summary>${esc(item.section)} · ${esc(item.finding.issue)} <span>${esc(verdictLabels[latest.verdict] || '미평가')}</span></summary><p class="small">분석 내용: ${esc(item.finding.hypothesis || item.finding.assessment || '')}</p><form data-evaluation-index="${index}"><div class="evaluation-selects"><label>판정<select name="verdict" required><option value="">선택하세요</option>${options(verdictLabels,latest.verdict)}</select></label><label>제안의 유용성<select name="usefulness"><option value="">미평가</option>${options(usefulnessLabels,latest.usefulness)}</select></label></div><label>확인된 원인·결과<textarea name="actual_result" maxlength="4000" rows="3">${esc(latest.actual_result || '')}</textarea></label><label>확인 근거 · 로그, 작업 최종 상태, 관련 링크<textarea name="evidence" maxlength="4000" rows="3">${esc(latest.evidence || '')}</textarea></label><button class="button" type="submit">평가 저장</button><span role="status" class="evaluation-status" aria-live="polite"></span></form>${latest.revision?`<details class="evaluation-history"><summary>수정 이력 · 최근 최대 20건</summary>${item.history.map(row=>`<article><strong>${esc(verdictLabels[row.verdict])} · ${esc(usefulnessLabels[row.usefulness] || '유용성 미평가')}</strong><p class="small">${esc(row.reviewer)} · ${esc(stamp(row.created_at))} KST · 수정 ${num(row.revision)}</p><p>${esc(row.actual_result)}</p><p>${esc(row.evidence)}</p></article>`).join('')}</details>`:''}</details>`;
  }).join('');
  if(!data.items.length)panel.insertAdjacentHTML('beforeend',empty('평가할 발견 사항이 없습니다','완료된 보고서의 발견 사항을 평가할 수 있습니다.'));
  panel.querySelectorAll('form[data-evaluation-index]').forEach(form=>form.addEventListener('submit',async event=>{
   event.preventDefault();const item=data.items[Number(form.dataset.evaluationIndex)],button=form.querySelector('button'),status=form.querySelector('[role="status"]');
   button.disabled=true;status.textContent='저장 중…';
   try{
    const values=Object.fromEntries(new FormData(form));values.usefulness=values.usefulness||null;
    const response=await fetch('/write/reports/'+encodeURIComponent(reportId)+'/evaluations',{method:'POST',headers:{'Content-Type':'application/json','X-AIOps-Web':'1'},body:JSON.stringify({...values,finding_key:item.finding_key,expected_revision:item.latest?.revision||0})});
    if(!response.ok){status.textContent=response.status===409?'다른 평가가 먼저 저장됐습니다. 입력 내용을 복사한 뒤 새로고침해 주세요.':response.status===401?'로그인이 만료됐습니다. 입력 내용을 복사한 뒤 다시 로그인해 주세요.':'저장하지 못했습니다. 입력 내용을 유지했습니다.';return;}
    const saved=await response.json();item.latest=saved;status.textContent='저장했습니다.';
    await loadEvaluations(reportId,ticket);
   }catch{status.textContent='연결을 확인해 주세요. 저장 여부가 불확실하면 새로고침해서 확인하세요.';}finally{button.disabled=false;}
  }));
 }catch{
  if(ticket===revision&&panel.isConnected)panel.innerHTML='<div class="section-unavailable">평가를 불러오지 못했습니다. 연결과 평가 DB 마이그레이션 적용 상태를 확인해 주세요.</div>';
 }
}

async function detailPage(id,ticket) {
 const data=await api('reports/'+encodeURIComponent(id));if(ticket!==revision)return;
 const report=data.result?.report;const quality=data.data_quality || {};
 const daily=data.kind==='daily'; const expected=daily?quality.expected_slots:quality.expected_daily_reports;
 const observed=daily?quality.observed_slots:quality.available_daily_reports;
 const ratio=expected?Math.min(100,Math.max(0,Number(observed || 0)/Number(expected)*100)):0;
 const childIds=Object.values(data.lineage?.daily_report_ids || {});
 content.innerHTML=`<a class="back-link" href="#reports?type=${esc(data.kind)}">${icon('arrow')}보고서 목록으로</a>`+head(`${kinds[data.kind] || ''} 분석 보고서`,`${period(data)} · ${data.report_id}`,'REPORT DETAILS',`<span class="date-chip">${badge(data.status)}</span>`)+`
 <div class="report-navigation" role="navigation" aria-label="보고서 구역"><span>보고서 탐색</span><button type="button" data-section="report-overview">종합 요약</button>${daily?'<button type="button" data-section="incident_analysis">장애 분석</button><button type="button" data-section="performance_analysis">성능 분석</button><button type="button" data-section="investigation">심화 조사</button>':''}<button type="button" data-section="report-limitations">분석 한계</button><button type="button" data-section="all-evidence">전체 근거</button><button type="button" data-section="report-evaluations">분석 평가</button>${data.operator_evaluations?'<button type="button" data-section="evaluation-rollup">분석 품질 검토</button>':''}</div>
 <div class="detail-layout"><div class="detail-main"><section class="panel detail-summary" id="report-overview"><div class="detail-period">${esc(period(data))} <span class="muted">· Asia/Seoul</span></div><h2>분석 요약</h2>${badge(report?.severity)}<p>${esc(report?.summary || (data.status==='FAILED'?'분석을 완료하지 못했습니다. 작업 현황에서 오류를 확인하세요.':'아직 완료된 분석 결과가 없습니다.'))}</p></section>
 <section class="panel"><div class="panel-heading"><h2>주요 발견 사항<span class="sub">${num(report?.findings?.length || 0)}개의 항목 · 관측 사실과 가설을 구분해 확인하세요.</span></h2></div>${report?.findings?.length?report.findings.map((finding,index)=>`<article class="finding"><div class="finding-head"><span class="finding-index">${String(index+1).padStart(2,'0')}</span><h3>${esc(finding.issue)}</h3></div><div class="finding-body"><h4>원인 가설</h4><p>${esc(finding.hypothesis)}</p><h4>확인 권고</h4><ul>${finding.recommended_checks.map(check=>`<li>${esc(check)}</li>`).join('')}</ul><h4>분석 근거 · 펼쳐서 보기</h4>${finding.evidence_ids.map(eid=>evidenceDisplay(eid,data)).join('')}</div></article>`).join(''):empty('표시할 발견 사항이 없습니다','분석 결과가 생성되면 근거와 함께 확인할 수 있습니다.')}</section>
 ${evaluationRollup(data)}
 ${daily?specialistSection('incident_analysis','장애 분석',data)+specialistSection('performance_analysis','성능 분석',data)+nextMemory(data)+scheduledHealth(data)+investigationSection(data):''}
 <section class="panel limitations" id="report-limitations"><h2>분석 한계 및 참고 사항</h2><ul>${(report?.limitations?.length?report.limitations:data.input_limitations || []).map(line=>`<li>${esc(line)}</li>`).join('') || '<li>등록된 참고 사항이 없습니다.</li>'}</ul></section></div>
 <aside class="detail-side"><section class="panel"><h3>보고서 정보</h3>${metadata([['분석 유형',esc(kinds[data.kind])],['수정 버전',`v${String(data.revision).padStart(4,'0')}`],['생성 시각',esc(stamp(data.created_at))],['완료 시각',esc(stamp(data.completed_at))],['분석 모델',esc(data.result?.model || '—')],['자동 변경',data.result?'수행하지 않음':'—'],['관측 이벤트',num(data.totals?.events)+'건'],...(data.error?[['오류',`<span class="error-code">${esc(data.error)}</span>`]]:[])])}</section>
 <section class="panel"><h3>데이터 수집 품질</h3>${badge(data.coverage_complete?'collected':qualitySummary(data).attention?'partial':'continuing',qualityText(data))}<div class="progress-track"><div class="progress-fill" style="width:${ratio}%"></div></div><div class="coverage-label"><span>${daily?'수집 실행 구간':'완료된 일일 보고서'}</span><span>${num(observed)} / ${num(expected)}</span></div><div class="quality-grid"><div class="quality-metric"><strong>${num(daily?data.source_batch_count:quality.missing_dates?.length)}</strong>${daily?'입력 배치':'누락 날짜'}</div><div class="quality-metric"><strong>${num(daily?quality.unclassified_level_events:quality.incomplete_daily_reports?.length)}</strong>${daily?'미분류 이벤트':'불완전 일일'}</div><div class="quality-metric"><strong>${num(daily?quality.encoding_error_events:quality.outdated_report_ids?.length)}</strong>${daily?'인코딩 오류':'추가 자료 있는 일일'}</div></div><p class="service-message">${esc(qualitySummary(data).detail)}</p>${daily?qualityDetails(data):''}</section>
 ${childIds.length?`<section class="panel"><h3>입력 일일 보고서</h3><div class="history-list">${childIds.map(child=>`<a href="${reportURL(child)}">${esc(child)}</a>`).join('')}</div></section>`:''}
 </aside></div><section class="panel" id="report-evaluations"><p class="evaluation-summary">평가를 불러오는 중…</p></section>${allEvidence(data)}`;bindCommon();connection(true);
 if(data.status==='COMPLETED')await loadEvaluations(id,ticket);
 else document.getElementById('report-evaluations').textContent='완료된 보고서에서 평가할 수 있습니다.';
}
async function collectionPage(query,ticket) {
 const params=new URLSearchParams(query);params.set('page_size','12');
 const [data,latest]=await Promise.all([api('collections?'+params),api('collections?page_size=1')]);if(ticket!==revision)return;
 const batch=latest.items[0];const services=Object.entries(batch?.coverage || {});
 content.innerHTML=head('수집 현황','최근 배치의 서비스별 처리 상태와 수집 이력을 확인하세요. 이어서 처리하는 상태는 수집 실패와 구분합니다.','COLLECTION STATUS')+`
 ${batch?`<div class="result-count">최근 수집 ${esc(stamp(batch.collected_at))} · 배치 ${esc(batch.batch_id)}</div><section class="service-grid">${services.map(([name,service])=>`<article class="service-card"><div class="service-card-head"><span>${esc(name)}</span>${badge(collectionState(service).tone,collectionState(service).label)}</div><div class="service-card-stats"><span><strong>${num(service.events)}</strong>이벤트</span><span><strong>${num(service.files)}</strong>파일</span><span><strong>${num(Math.round((service.bytes_read||0)/1024))}</strong>KB 읽음</span></div>${service.warnings?.length?`<div class="service-warnings ${collectionState(service).attention?'':'service-continuing'}">${[...new Set(service.warnings.map(reason=>warningLabels[reason] || '추가 확인 항목: '+reason))].map(text=>`<p>${esc(text)}</p>`).join('')}</div>`:`<div class="service-message">${service.status==='disabled'?'수집 대상에서 비활성화되어 있습니다.':'이번 실행에서 추가 확인할 사항이 없습니다.'}</div>`}</article>`).join('')}</section>`:empty('아직 수집 배치가 없습니다','정기 수집이 시작되면 서비스별 현황이 표시됩니다.')}
 <section class="panel table-section"><div class="panel-heading"><h2>수집 배치 이력<span class="sub">DB에 등록된 배치 기준 · 서비스 정상 여부와는 별개입니다.</span></h2></div>${data.items.length?`<div class="table-wrap"><table class="data-table"><thead><tr><th>배치 ID</th><th>수집 시각 · KST</th><th>이벤트</th><th>읽은 용량</th><th>수집 범위</th></tr></thead><tbody>${data.items.map(row=>{const sources=Object.values(row.coverage).filter(s=>s.status!=='disabled');const complete=sources.filter(s=>s.status==='collected').length;const attention=sources.filter(s=>collectionState(s).attention).length;const continuing=sources.filter(s=>collectionState(s).tone==='continuing').length;return `<tr><td class="batch-name">${esc(row.batch_id)}</td><td class="numeric">${esc(stamp(row.collected_at))}</td><td class="numeric">${num(row.totals?.events)}</td><td class="numeric">${num(Math.round((row.totals?.bytes_read||0)/1024))} KB</td><td>${badge(attention?'partial':continuing?'continuing':'collected',`완료 ${complete} · 이어 확인 ${continuing} · 참고 ${attention}`)}</td></tr>`;}).join('')}</tbody></table></div>`:empty('등록된 이력이 없습니다','다음 수집 이후 등록 상태를 확인해 주세요.')}${pager(data)}</section>`;bindCommon();bindPages();connection(true);
}
async function jobsPage(query,ticket) {
 const params=new URLSearchParams(query);params.set('page_size','12');const data=await api('jobs?'+params);if(ticket!==revision)return;
 content.innerHTML=head('분석 작업 현황','작업의 진행 상태와 처리 결과를 확인하세요.','ANALYSIS ACTIVITY')+`
 <form id="job-filters" class="filterbar"><label class="field"><span>작업 상태</span><select name="status">${option('','전체 상태',params.get('status')||'')}${['PENDING','RUNNING','COMPLETED','FAILED','TIMEOUT','CANCELLED'].map(key=>option(key,labels[key],params.get('status'))).join('')}</select></label><button class="button" type="submit">${icon('search')}조회</button></form>
 <section class="panel">${data.items.length?`<div class="table-wrap"><table class="data-table"><thead><tr><th>대상 보고서</th><th>작업 상태</th><th>시도</th><th>접수 시각 · KST</th><th>완료 시각 · KST</th><th>오류</th></tr></thead><tbody>${data.items.map(row=>`<tr><td><a class="row-title" href="${reportURL(row.report_id)}">${esc(row.report_id)}</a><span class="row-sub">${esc(row.job_id)}</span></td><td>${badge(row.status)}</td><td class="numeric">${num(row.attempt_count)} / ${num(row.max_attempts)}</td><td class="numeric small">${esc(stamp(row.requested_at))}</td><td class="numeric small">${esc(stamp(row.finished_at))}</td><td>${row.error?`<span class="error-code">${esc(row.error)}</span>`:'<span class="muted">—</span>'}</td></tr>`).join('')}</tbody></table></div>`:empty('해당하는 작업이 없습니다','등록된 분석 작업은 상태별로 확인할 수 있습니다.')}${pager(data)}</section>`;
 document.getElementById('job-filters').addEventListener('submit',event=>{event.preventDefault();const values=new URLSearchParams();const value=new FormData(event.currentTarget).get('status');if(value)values.set('status',value);const target='#jobs?'+values;if(location.hash===target)render();else location.hash=target;});bindCommon();bindPages();connection(true);
}
function bindCommon(){
 document.getElementById('refresh')?.addEventListener('click',()=>render());
 document.querySelectorAll('[data-section]').forEach(button=>button.addEventListener('click',()=>{
  document.getElementById(button.dataset.section)?.scrollIntoView({behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',block:'start'});
  document.querySelectorAll('[data-section]').forEach(item=>item.classList.toggle('selected',item===button));
 }));
}
function showToast(text){const toast=document.getElementById('toast');toast.textContent=text;toast.hidden=false;setTimeout(()=>toast.hidden=true,3500);}
let stopLiveLogs=()=>{};
async function logsPage(ticket) {
 const data=await api('logs/services');if(ticket!==revision)return;
 content.innerHTML=head('서비스 로그','설정된 서비스 로그를 조회합니다. 5분 수집·분석과 별도로 동작합니다.','SERVICE LOGS')+`<section class="panel live-logs"><form class="filterbar" id="log-controls"><label class="field"><span>서비스</span><select id="log-service">${data.items.map(row=>`<option value="${esc(row.service)}">${esc(row.service)}</option>`).join('')}</select></label><label class="field"><span>로그 파일</span><select id="log-file"><option value="">최근 활성 로그 자동</option></select></label><label class="field"><span>검색</span><input id="log-search" type="search" placeholder="현재 표시 기록에서 검색"></label><label class="field"><span>로그 수준</span><select id="log-level"><option value="">전체</option>${['ERROR','WARNING','INFO','DEBUG','UNKNOWN'].map(level=>`<option>${level}</option>`).join('')}</select></label><label class="checkbox"><input id="log-scroll" type="checkbox" checked>자동 스크롤</label><button class="button" type="button" id="log-pause">일시정지</button></form><div class="log-status" id="log-status" role="status">로그 연결 준비 중</div><p class="log-scope">최대 1,000줄을 표시합니다. 검색·수준 필터는 현재 표시 기록에만 적용됩니다. 파일 목록·최근 기록 조회는 범위가 제한되며 전체 보관 로그가 아닙니다.</p><pre class="log-output" id="log-output" tabindex="0" aria-label="서비스 실시간 로그"></pre></section>`;
 if(!data.items.length){document.getElementById('log-status').textContent='활성화된 파일 로그 수집 대상이 없습니다.';return;}
 const service=document.getElementById('log-service'),file=document.getElementById('log-file'),search=document.getElementById('log-search'),level=document.getElementById('log-level'),scroll=document.getElementById('log-scroll'),pause=document.getElementById('log-pause'),status=document.getElementById('log-status'),output=document.getElementById('log-output');
 let source=null,timer=null,cursor='',rows=[],paused=false,disposed=false,selection=0;
 const noticeLabels={active_file_changed:'새 활성 로그 파일로 전환했습니다',file_rewritten:'파일 재작성을 감지해 최근 기록부터 표시합니다',file_rotated_or_truncated:'로그 교체·축소를 감지해 최근 기록부터 표시합니다',oversized_line_skipped:'크기 제한을 넘는 기록을 생략했습니다',display_limit_older_lines_omitted:'표시 한도로 일부 이전 기록을 생략했습니다'};
 function draw(){const query=search.value.toLowerCase();output.textContent=rows.filter(row=>(!level.value||row.level===level.value)&&(!query||row.text.toLowerCase().includes(query))).map(row=>row.text).join('\n');if(scroll.checked)output.scrollTop=output.scrollHeight;}
 function disconnect(){if(source)source.close();source=null;clearTimeout(timer);}
 function connect(){
  if(disposed||paused)return;
  disconnect();const params=new URLSearchParams({service:service.value});if(file.value)params.set('file_id',file.value);if(cursor)params.set('cursor',cursor);
  status.textContent='로그 연결 중';source=new EventSource('/logs/stream?'+params);
  source.onmessage=event=>{if(disposed)return;let payload;try{payload=JSON.parse(event.data);}catch{return;}
   if(payload.event==='error'){status.textContent='로그를 조회하지 못했습니다. 파일 선택·수집 경로·권한을 확인하세요.';disconnect();return;}
   cursor=payload.cursor;rows.push(...payload.entries);if(rows.length>1000)rows=rows.slice(-1000);draw();
   const notices=(payload.notices || []).map(name=>noticeLabels[name] || '조회 범위 참고 사항');
   status.textContent='실시간 연결 · '+num(rows.length)+'줄'+(notices.length?' · '+notices.join(' · '):'');connection(true);
  };
  source.onerror=()=>{disconnect();if(disposed||paused)return;status.textContent='연결을 다시 확인하고 있습니다';timer=setTimeout(async()=>{try{await api('logs/services');if(!disposed&&!paused)connect();}catch{if(!disposed)status.textContent='연결할 수 없습니다. 다시 조회하거나 로그인 상태를 확인하세요.';}},3000);};
 }
 async function chooseService(){
  disconnect();cursor='';rows=[];draw();const current=++selection;status.textContent='로그 파일 조회 중';
  try{const listing=await api('logs/files?'+new URLSearchParams({service:service.value}));if(disposed||current!==selection)return;
   file.innerHTML='<option value="">최근 활성 로그 자동</option>'+listing.items.map(item=>`<option value="${esc(item.file_id)}">${esc(item.label)} · ${esc(stamp(new Date(item.modified_at*1000).toISOString()))}</option>`).join('');
   if(!listing.items.length){status.textContent='설정된 경로에서 조회 가능한 로그 파일이 없습니다.';return;}
   if(listing.limited)status.textContent='탐색 한도 내 최근 파일만 표시합니다';connect();
  }catch{if(!disposed)status.textContent='로그 파일 목록을 조회하지 못했습니다.';}
 }
 service.addEventListener('change',chooseService);file.addEventListener('change',()=>{disconnect();cursor='';rows=[];draw();connect();});
 search.addEventListener('input',draw);level.addEventListener('change',draw);scroll.addEventListener('change',draw);
 pause.addEventListener('click',()=>{paused=!paused;pause.textContent=paused?'다시 연결':'일시정지';if(paused){disconnect();status.textContent='일시정지 · 다시 연결하면 제한된 범위에서 이어 읽습니다';}else connect();});
 document.getElementById('log-controls').addEventListener('submit',event=>event.preventDefault());
 stopLiveLogs=()=>{disposed=true;disconnect();};await chooseService();bindCommon();
}
async function render(){
 stopLiveLogs();
 const ticket=++revision;const [route,query='']=(location.hash.slice(1)||'dashboard').split('?');const tab=route.startsWith('report/')?'reports':route;
 state.tab=tab;
 const nav=[['dashboard','대시보드'],['reports','분석 보고서'],['collections','수집 현황'],['jobs','작업 현황'],['logs','서비스 로그']];
 document.getElementById('navigation').innerHTML=nav.map(([key,label])=>`<a href="#${key}" title="${label}" class="${tab===key?'active':''}" ${tab===key?'aria-current="page"':''}>${icon(key)}<span>${label}</span>${tab===key?'<span class="nav-arrow">›</span>':''}</a>`).join('');
 document.getElementById('breadcrumb').textContent=nav.find(([key])=>key===tab)?.[1] || '대시보드';
 content.innerHTML='<div class="loading"><span class="spinner"></span>운영 데이터를 불러오는 중입니다.</div>';
 try{
  if(route.startsWith('report/'))await detailPage(decodeURIComponent(route.slice(7)),ticket);
  else if(tab==='reports')await reportsPage(query,ticket);
  else if(tab==='collections')await collectionPage(query,ticket);
  else if(tab==='jobs')await jobsPage(query,ticket);
  else if(tab==='logs')await logsPage(ticket);
  else await dashboard(ticket);
  if(ticket!==revision)return;
  document.getElementById('updated').textContent='마지막 조회 '+stamp(new Date().toISOString())+' KST';
 }catch(error){
  if(ticket!==revision)return;
  const messages={api_authentication:'웹 서버와 API의 인증 설정을 확인해 주세요.',not_found:'요청한 보고서를 찾을 수 없습니다.',invalid_filter:'조회 조건을 확인해 주세요.',busy:'다른 작업이 진행 중입니다. 잠시 후 다시 조회해 주세요.'};
  content.innerHTML=`<section class="error-panel">${icon('warning')}<h2>${error.message==='not_found'?'보고서가 없습니다':'데이터를 불러오지 못했습니다'}</h2><p>${esc(messages[error.message] || 'API 연결 상태를 확인하고 잠시 후 다시 조회해 주세요.')}</p><button class="button" id="refresh">${icon('refresh')}다시 조회</button></section>`;
  connection(false);bindCommon();
 }
}
window.addEventListener('hashchange',()=>{window.scrollTo(0,0);render();});
render();

document.getElementById('logout')?.addEventListener('click',async()=>{stopLiveLogs();try{await fetch('/auth/logout',{method:'POST',headers:{'X-AIOps-Web':'1'}});}finally{location.replace('/login');}});
window.addEventListener('pagehide',()=>stopLiveLogs());
