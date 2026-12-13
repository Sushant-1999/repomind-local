'use strict';
const $ = id => document.getElementById(id);
const token = location.hash.slice(1);
// Keep the launch token out of the address bar once this tab has read it.
if (token) history.replaceState(null, '', location.pathname);
const threads = [];
let active, session, busy = false;
const q = $('question');
const scope = $('repository');

function el(tag, cls, text) {
  const item = document.createElement(tag);
  if (cls) item.className = cls;
  if (text !== undefined) item.textContent = text;
  return item;
}
function icon(name) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  const use = document.createElementNS(ns, 'use');
  use.setAttribute('href', '#' + name);
  svg.setAttribute('aria-hidden', 'true');
  svg.append(use);
  return svg;
}
function button(label, glyph, action, cls = '') {
  const b = el('button', cls);
  b.type = 'button';
  b.title = label;
  b.setAttribute('aria-label', label);
  if (glyph) b.append(icon(glyph));
  b.onclick = action;
  return b;
}
async function api(path, data, preview, tick) {
  const headers = {'Content-Type':'application/json','X-RepoMind':token};
  if (preview) headers.Accept = 'application/x-ndjson';
  const res = await fetch(path, {method: 'POST', cache: 'no-store', credentials: 'omit',
    headers, body:JSON.stringify(data)});
  if (res.headers.get('Content-Type')?.startsWith('application/x-ndjson')) {
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
    let pending = '', evidence;
    while (true) {
      const {done, value} = await reader.read();
      if (done) throw new Error('Answer interrupted. Check the RepoMind terminal.');
      const lines = (pending + value).split('\n');
      pending = lines.pop();
      for (const line of lines) {
        const message = JSON.parse(line);
        if (message.error) throw new Error(message.error);
        if (message.elapsed) tick(message.elapsed);
        if (message.preview) {
          evidence = message.preview;
          preview(evidence);
        }
        if (message.partial && evidence) preview({...evidence, ...message.partial});
        if (message.answer && evidence) return {...evidence, ...message.answer};
      }
    }
  }
  const result = await res.json();
  if (!res.ok) throw new Error(result.error || 'Request failed.');
  return result;
}
function pick(thread) {
  if (active) active.draft = q.value;
  active = thread;
  q.value = thread.draft;
  scope.value = thread.repo;
  $('style').value = thread.style;
  $('quality').value = thread.quality;
  $('diagrams').value = thread.diagrams;
  if (matchMedia('(max-width:800px)').matches) document.body.classList.remove('fold');
  $('notice').textContent = '';
  render();
  q.focus();
}
function fresh(repo = '') {
  pick({repo, turns:[], style:'auto', quality:active?.quality || 'detailed',
        diagrams:active?.diagrams || 'auto', draft:''});
}
function title(t) {
  return t.turns[0]?.question || 'New chat';
}
function recent() {
  $('recent').replaceChildren();
  for (const t of threads) {
    const row = el('div', 'chatRow' + (t === active ? ' selected' : ''));
    const open = button(title(t),'bubble',() => pick(t));
    open.append(el('span','',title(t)));
    const remove = button('Delete chat','x',() => {
      if (t.turns.at(-1).pending) return;
      threads.splice(threads.indexOf(t),1);
      if (t === active) fresh();
      else recent();
    },'icon');
    remove.disabled = !!t.turns.at(-1).pending;
    row.append(open, remove);
    $('recent').append(row);
  }
}
function updateInput() {
  $('send').disabled = !session || busy || !q.value.trim();
  q.disabled = !session;
  $('hint').textContent = busy ? 'One local request is running…' : 'Enter to send · Shift + Enter for a new line';
}
function prompt(text, style) {
  $('style').value = style;
  active.style = style;
  q.value = text;
  q.focus();
  const gap = text.indexOf('…');
  if (gap !== -1) q.setSelectionRange(gap, gap + 1);
  updateInput();
}
function ideas() {
  const choices = session.lexical ? [
    ['code','Find a function or symbol','…','auto'],
    ['flow','Find a route or event','…','auto']
  ] : [
    ['learn','Teach me a service from scratch',
      'Teach me … from scratch as a new engineer. Start with the business problem and explain the key concepts in plain language. ' +
      'How does the service start? Walk through one realistic request, including validation, state changes, dependencies, output and failure handling. ' +
      'Explain why the steps matter. Separate what the code shows from assumptions and missing evidence.', 'learn', {service:true,quality:'detailed'}],
    ['learn','Explain a concept from first principles','Teach me how … works here, starting with the underlying concept. Walk through an example.','learn'],
    ['flow','Map a service and trace a request','Draw high-level and implementation diagrams for … . Explain its purpose, then trace one request, data changes, failure paths and missing links.','architecture'],
    ['code','Walk through an implementation','Walk through … with a concrete input. Explain the branches, output and failure paths.','deep']
  ];
  for (const [glyph, label, text, style, options] of choices) {
    const b = button(label, glyph, () => {
      if (options?.quality) $('quality').value = active.quality = options.quality;
      prompt(options?.service && active.repo ? text.replace('…', active.repo) : text, style);
    },'idea');
    b.append(el('span','',label),icon('arrow'));
    $('ideas').append(b);
  }
}
function sourcePanel(hits) {
  const panel = el('details');
  const repos = new Set(hits.map(hit => hit[0]));
  panel.append(el('summary','',hits.length+' source excerpts · '+repos.size+' '+(repos.size===1?'repository':'repositories')));
  for (const [i,[repo,path,a,b,body]] of hits.entries()) {
    const item = el('details');
    item.append(el('summary','', '['+(i+1)+'] '+repo+'/'+path+':'+a+'–'+b));
    item.ontoggle = () => {
      if (!item.open || item.childElementCount > 1) return;
      const pre = el('pre');
      body.split('\n').forEach((line,n) => pre.append(el('span','',a+n),line+'\n'));
      item.append(pre);
    };
    panel.append(item);
  }
  return panel;
}
function citations(parent, refs, panel, line) {
  for (const ref of refs) {
    const target = panel.children[ref];
    const b = button(target.firstChild.textContent, null, () => {
      panel.open = target.open = true;
      target.firstChild.focus({preventScroll:true});
      target.scrollIntoView({block:'center'});
      if (line) requestAnimationFrame(() => {
        target.ontoggle();
        panel.querySelector('.highlight')?.classList.remove('highlight');
        const marker = Array.from(target.querySelectorAll('pre span')).find(s => Number(s.textContent) === line);
        marker?.classList.add('highlight');
        marker?.scrollIntoView({block:'center'});
      });
    },'cite');
    b.textContent = ref;
    parent.append(b);
  }
}
function paragraph(block, panel) {
  const p = el('p');
  // Source and model text always enter the page as text nodes.
  block.text.split(/(`[^`]+`)/g).forEach((s,i) => p.append(i%2 ? el('code','',s.slice(1,-1)) : s));
  citations(p, block.sources, panel);
  return p;
}
function flowMap(result, panel) {
  const box = el('section','flowMap');
  const top = el('div','flowHeader');
  const heading = el('strong','','Source map');
  heading.prepend(icon('flow'));
  const choices = el('div','mapChoices');
  const body = el('div','mapBody');
  const legend = el('div','mapLegend');
  top.append(heading,choices);
  box.append(top,body,legend);
  function show(key) {
    for (const b of choices.children) b.setAttribute('aria-pressed', String(b.value === key));
    body.replaceChildren();
    const edges = result.diagram[key];
    if (key === 'system' && result.diagram.path.length) {
      const path = result.diagram.path;
      const [repo] = result.hits[path[0].sources[0]-1];
      body.append(el('div','mapFile','Possible local path · ' + repo));
      const trail = el('div','mapPath');
      const start = el('div','node',path[0].left);
      citations(start, [path[0].sources[0]], panel);
      trail.append(start);
      for (const e of path) {
        const target = el('div','node',e.right);
        citations(target, [e.sources[1]], panel);
        trail.append(el('span','', e.label + ' ⇢'), target);
      }
      body.append(trail,el('div','mapFile','Service boundaries and files'));
    }
    if (!edges.length) body.append(el('div','mapEmpty','No matching code patterns in these excerpts.'));
    let source;
    for (const edge of edges) {
      if (key === 'code' && edge.sources[0] !== source) {
        source = edge.sources[0];
        const [repo,path,a,b] = result.hits[source-1];
        const group = el('div','mapFile',repo + '/' + path + ':' + a + '–' + b);
        body.append(group);
      }
      const row = el('div','mapRow' + (edge.possible ? ' possible' : ''));
      const link = el('div','mapLink',edge.label);
      if (edge.possible) link.append(el('small','','possible'));
      const refs = el('div','mapRefs',edge.line ? 'L' + edge.line : '');
      citations(refs, edge.sources, panel, edge.line);
      row.append(el('div','node',edge.left), link, el('div','node',edge.right), refs);
      body.append(row);
    }
    legend.textContent = key === 'system'
      ? 'Static source patterns. Dashed arrows mark possible links. Passing an argument does not prove it runs.'
      : 'Source order within each excerpt. Branches can take different paths. Select a number to jump to the line.';
    body.scrollTop = 0;
  }
  for (const [key, label] of [['system','High level'],['code','Implementation']]) {
    const b = button(label, null, () => show(key));
    b.value = key;
    b.textContent = label;
    choices.append(b);
  }
  show('system');
  return box;
}
function diagnostics(result) {
  const {stats:s, blocks, skipped, hits} = result;
  const details = el('details','diagnostics');
  const cited = new Set(blocks.flatMap(b => b.sources.map(i => hits[i-1][0])));
  const timing = [s.search_ms + ' ms search'];
  if (s.answer_ms !== undefined) timing.push((s.answer_ms/1000).toFixed(1) + ' s answer');
  if (s.passes) timing.push(s.passes + (s.passes===1 ? ' pass' : ' passes'));
  details.append(el('summary','',timing.join(' · ')));
  const notes = [s.search + ' search · ' + blocks.length + ' paragraphs · ' + cited.size + ' repositories cited'];
  if (s.added) notes.push(s.added + ' additional paragraphs passed the second check.');
  if (s.recovered) notes.push(s.recovered + ' paragraphs recovered on retry.');
  if (s.followed) notes.push('Followed ' + s.followed + ' local function definitions.');
  if (s.uncited) notes.push('Requested repositories missing from the prose · ' + s.uncited);
  if (s.rejected) notes.push('First pass rejected ' + s.rejected + ' · ' + s.reasons.join(', '));
  if (s.second_reasons?.length) notes.push('Second pass · ' + s.second_reasons.join(', '));
  if (skipped) notes.push(skipped + ' omitted after source checks.');
  if (s.gaps?.length) notes.push('Sections without a separate paragraph · ' + s.gaps.join(', '));
  if (s.load_duration) notes.push('Model loading · ' + (s.load_duration/1e9).toFixed(2) + ' s');
  if (s.eval_count && s.eval_duration) notes.push('Generation · ' + (s.eval_count*1e9/s.eval_duration).toFixed(1) + ' tokens/s');
  for (const note of notes) details.append(el('div','',note));
  return details;
}
function turnView(turn) {
  const box = el('article','turn');
  const byline = el('div','speaker');
  byline.append(icon('logo'),'RepoMind',el('small','',turn.label));
  box.append(el('div','question',turn.question),byline);
  if (turn.pending && !turn.result) {
    box.append(el('div','wait',session.lexical ? 'Searching the local index…' : 'Reading sources and preparing an explanation…'));
    return box;
  }
  const actions = el('div','actions');
  if (turn.error) {
    box.append(el('div','warning',turn.error));
  } else {
    const {hits, blocks, skipped, warning, scope:targets, outline} = turn.result;
    const panel = turn.panel ??= sourcePanel(hits);
    if (targets) {
      box.append(el('div','scopeNote','Searching only ' + targets.join(' · ')));
      const missing = targets.filter(name => !hits.some(hit => hit[0] === name));
      if (missing.length) box.append(el('div','warning','No excerpts selected for ' + missing.join(', ')));
    }
    if (warning) box.append(el('div','warning', (blocks.length ? '' : 'No usable explanation. ') + warning));
    const gaps = turn.result.stats?.lesson_gaps;
    if (!turn.pending && gaps?.length) {
      box.append(el('div','scopeNote','Partial lesson. Missing sections · ' + gaps.join(', ')));
    }
    let section = '';
    for (const block of blocks) {
      if (section !== block.section && block.section !== 'Answer') box.append(el('h3','',block.section));
      section = block.section;
      box.append(paragraph(block, panel));
    }
    if (turn.pending) {
      const message = blocks.length ? 'Working on the remaining sections…' : 'Sources ready · Writing the explanation locally…';
      turn.wait = el('div','wait',message);
      box.append(turn.wait);
    }
    if (turn.result.diagram && (session.lexical || blocks.length)) box.append(turn.map ??= flowMap(turn.result, panel));
    if (turn.pending) {
      box.append(panel);
      return box;
    }
    if (!warning && (skipped || turn.result.stats?.supplement_failed)) {
      const message = skipped ? skipped + (skipped === 1 ? ' paragraph was' : ' paragraphs were') +
        ' omitted after source checks. Open the timing details for the reason.' :
        'The additional explanation could not be completed. The first answer is shown.';
      box.append(el('div','warning',message));
    }
    if (outline) {
      box.append(el('h3','','Source guide · static matches'));
      for (const note of outline) box.append(paragraph(note, panel));
    }
    if (session.lexical && !turn.result.diagram) panel.open = panel.children[1].open = true;
    box.append(panel);
    if (turn.result.stats && !session.lexical) box.append(diagnostics(turn.result));
    if (blocks.length || (session.lexical && turn.result.diagram)) {
      const copy = button('Copy answer with references','copy', async () => {
        const parts = [];
        for (const b of blocks) parts.push(b.section+'\n'+b.text+' '+b.sources.map(i=>'['+i+']').join(' '));
        if (turn.result.diagram) {
          for (const [key,label] of [['path','Candidate path'],['system','Service map'],['code','Implementation map']]) {
            if (!turn.result.diagram[key].length) continue;
            parts.push(label + ' · Dashed arrows indicate possible links');
            for (const e of turn.result.diagram[key]) {
              parts.push(e.left+' — '+e.label+(e.possible?' ⇢ ':' → ')+e.right+' '+e.sources.map(i=>'['+i+']').join(' '));
            }
          }
        }
        const text = parts.join('\n\n');
        const refs = hits.map(([r,f,a,b],i) => '['+(i+1)+'] '+r+'/'+f+':'+a+'-'+b);
        try {
          await navigator.clipboard.writeText(text+'\n\n'+refs.join('\n'));
          copy.lastChild.textContent = 'Copied';
        } catch { copy.lastChild.textContent = 'Clipboard unavailable'; }
      });
      copy.append(el('span','','Copy'));
      actions.append(copy);
    }
  }
  const edit = button('Edit question', 'arrow', () => prompt(turn.question,turn.style));
  edit.append('Edit question');
  actions.append(edit);
  box.append(actions);
  return box;
}
function render(scroll = true) {
  $('title').textContent = title(active);
  $('welcome').hidden = !!active.turns.length;
  $('thread').replaceChildren(...active.turns.map(turnView));
  recent();
  updateInput();
  const last = $('thread').lastElementChild;
  if (last && scroll) last.scrollIntoView({block:'start'});
}
async function send(event) {
  event.preventDefault();
  const question = q.value.trim();
  if (busy || !question || !session) return;
  if (new TextEncoder().encode(question).length > 1600) {
    $('notice').textContent = 'Shorten the question to 1,600 UTF-8 bytes.';
    return;
  }
  $('notice').textContent = '';
  const t = active;
  const history = t.turns.filter(turn => turn.result).slice(-3).map(turn => ({
    question:turn.question, summary:turn.result.blocks.map(b => b.text).join(' ').slice(0,600)
  }));
  const turn = {question, pending:true, style:t.style,
    label:session.lexical ? 'Search' : $('style').selectedOptions[0].textContent + ' · ' + $('quality').selectedOptions[0].textContent};
  busy = true;
  t.turns.push(turn);
  if (t.turns.length > 30) t.turns.shift();
  if (threads.includes(t)) threads.splice(threads.indexOf(t), 1);
  threads.unshift(t);
  if (threads.length > 20) threads.pop();
  q.value = t.draft = '';
  render();
  try {
    turn.result = await api('/ask',{question,style:t.style,quality:t.quality,diagrams:t.diagrams,repo:t.repo || null,history}, data => {
      turn.result = data;
      if (data.model) showModel(data.model);
      if (t === active) render(!turn.panel);
    }, seconds => {
      if (turn.wait) turn.wait.textContent = (turn.result.blocks.length ? 'Working on the remaining sections' : 'Writing the explanation locally') + ' · ' + seconds + ' s';
    });
  } catch (e) {
    const error = e instanceof TypeError ? 'Connection lost. Check the local RepoMind terminal.' : e.message;
    if (turn.result) turn.result.warning = error;
    else turn.error = error;
  } finally {
    busy = turn.pending = false;
    if (t === active) render(!turn.panel);
    else { recent(); updateInput(); }
  }
}
$('new').onclick = $('quick').onclick = () => fresh(scope.value);
$('toggle').onclick = $('shade').onclick = () => document.body.classList.toggle('fold');
scope.onchange = () => {
  const draft = q.value;
  const style = active.style;
  fresh(scope.value);
  q.value = draft;
  $('style').value = active.style = style;
  updateInput();
};
$('style').onchange = () => active.style = $('style').value;
$('quality').onchange = () => active.quality = $('quality').value;
$('diagrams').onchange = () => active.diagrams = $('diagrams').value;
q.oninput = updateInput;
q.onkeydown = e => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) send(e);
};
document.onkeydown = e => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase()==='k') {
    e.preventDefault();
    fresh(scope.value);
  }
  if (e.key === 'Escape' && matchMedia('(max-width:800px)').matches) document.body.classList.remove('fold');
};
$('composer').onsubmit = send;
function showModel(model) {
  $('model').lastChild.textContent = model ? 'Gemma 4 · ' + model.split(':')[1].toUpperCase() : 'Offline search';
  $('modelNote').hidden = !model || model === session.requested;
  $('modelNote').textContent = $('modelNote').hidden ? '' :
    session.requested + ' is unavailable locally. Using ' + model + ' for this chat.';
}
fresh();
api('/session',{}).then(data => {
  session = data;
  for (const repo of data.repos) scope.add(new Option(repo,repo));
  $('connection').className = 'ready';
  $('connection').lastChild.textContent = data.repos.length+' '+(data.repos.length===1?'repository':'repositories')+' · Local';
  showModel(data.model);
  $('stylePicker').hidden = data.lexical;
  $('qualityPicker').hidden = data.lexical;
  if (data.lexical) {
    $('intro').textContent = 'Search the local index for source excerpts without AI.';
    q.placeholder = 'Find code, a route or a symbol…';
  }
  ideas();
  updateInput();
  q.focus();
}).catch(e => {
  $('connection').lastChild.textContent = 'Disconnected';
  $('notice').textContent = e.message;
});
