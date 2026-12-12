'use strict';
const $ = id => document.getElementById(id);
const token = location.hash.slice(1);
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
async function api(path, data) {
  const res = await fetch(path, {method: 'POST', cache: 'no-store', credentials: 'omit',
    headers: {'Content-Type':'application/json','X-RepoMind':token}, body:JSON.stringify(data)});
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
  if (matchMedia('(max-width:800px)').matches) document.body.classList.remove('fold');
  $('notice').textContent = '';
  render();
  q.focus();
}
function fresh(repo = '') {
  pick({repo, turns:[], style:'auto', quality:active?.quality || 'detailed', draft:''});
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
    ['learn','Explain a concept from first principles','Teach me how … works here, starting with the underlying concept. Walk through an example.','learn'],
    ['flow','Trace a request across services','Trace … from its entry point across services. Explain what changes at each step and where the evidence stops.','architecture'],
    ['code','Walk through an implementation','Walk through … with a concrete input. Explain the branches, output and failure paths.','deep']
  ];
  for (const [glyph, label, text, style] of choices) {
    const b = button(label, glyph, () => prompt(text,style),'idea');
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
function paragraph(block, panel) {
  const p = el('p');
  // Source and model text always enter the page as text nodes.
  block.text.split(/(`[^`]+`)/g).forEach((s,i) => p.append(i%2 ? el('code','',s.slice(1,-1)) : s));
  for (const ref of block.sources) {
    const target = panel.children[ref];
    const b = button(target.firstChild.textContent, null, () => {
      panel.open = target.open = true;
      target.firstChild.focus({preventScroll:true});
      target.scrollIntoView({block:'center'});
    },'cite');
    b.textContent = ref;
    p.append(b);
  }
  return p;
}
function diagnostics(result) {
  const {stats:s, blocks, skipped, hits} = result;
  const details = el('details','diagnostics');
  const cited = new Set(blocks.flatMap(b => b.sources.map(i => hits[i-1][0])));
  const timing = [s.search_ms + ' ms search', (s.answer_ms/1000).toFixed(1) + ' s answer'];
  if (s.passes) timing.push(s.passes + (s.passes===1 ? ' pass' : ' passes'));
  details.append(el('summary','',timing.join(' · ')));
  const notes = [s.search + ' search · ' + blocks.length + ' paragraphs · ' + cited.size + ' repositories cited'];
  if (s.added) notes.push(s.added + ' additional paragraphs passed the second check.');
  if (s.recovered) notes.push(s.recovered + ' paragraphs recovered on retry.');
  if (s.rejected) notes.push('First pass rejected ' + s.rejected + ' · ' + s.reasons.join(', '));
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
  if (turn.pending) {
    box.append(el('div','wait',session.lexical ? 'Searching the local index…' : 'Reading sources and preparing an explanation…'));
    return box;
  }
  const actions = el('div','actions');
  if (turn.error) {
    box.append(el('div','warning',turn.error));
  } else {
    const {hits, blocks, skipped, warning, scope:targets, outline} = turn.result;
    const panel = sourcePanel(hits);
    if (targets) {
      box.append(el('div','scopeNote','Searching only ' + targets.join(' · ')));
      const missing = targets.filter(name => !hits.some(hit => hit[0] === name));
      if (missing.length) box.append(el('div','warning','No excerpts selected for ' + missing.join(', ')));
    }
    let section = '';
    for (const block of blocks) {
      if (section !== block.section && block.section !== 'Answer') box.append(el('h3','',block.section));
      section = block.section;
      box.append(paragraph(block, panel));
    }
    if (warning) box.append(el('div','warning',warning));
    else if (skipped || turn.result.stats?.supplement_failed) {
      const message = skipped ? skipped + (skipped === 1 ? ' paragraph was' : ' paragraphs were') +
        ' omitted after source checks. Open the timing details for the reason.' :
        'The additional explanation could not be completed. The first answer is shown.';
      box.append(el('div','warning',message));
    }
    if (outline) {
      box.append(el('h3','','Source guide · static matches'));
      for (const note of outline) box.append(paragraph(note, panel));
    }
    panel.open = !blocks.length && !outline;
    if (panel.open) panel.children[1].open = true;
    box.append(panel);
    if (turn.result.stats && !session.lexical) box.append(diagnostics(turn.result));
    if (blocks.length) {
      const copy = button('Copy answer with references','copy', async () => {
        const text = blocks.map(b => b.text+' '+b.sources.map(i=>'['+i+']').join(' ')).join('\n\n');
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
function render() {
  $('title').textContent = title(active);
  $('welcome').hidden = !!active.turns.length;
  $('thread').replaceChildren(...active.turns.map(turnView));
  recent();
  updateInput();
  const last = $('thread').lastElementChild;
  if (last) last.scrollIntoView({block:'start'});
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
    turn.result = await api('/ask',{question,style:t.style,quality:t.quality,repo:t.repo || null,history});
  } catch (e) {
    turn.error = e instanceof TypeError ? 'Connection lost. Check the local RepoMind terminal.' : e.message;
  } finally {
    busy = turn.pending = false;
    if (t === active) render();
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
fresh();
api('/session',{}).then(data => {
  session = data;
  for (const repo of data.repos) scope.add(new Option(repo,repo));
  $('connection').className = 'ready';
  $('connection').lastChild.textContent = data.repos.length+' '+(data.repos.length===1?'repository':'repositories')+' · Local';
  $('model').lastChild.textContent = data.lexical ? 'Offline search' : 'Gemma 4 · 12B';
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
