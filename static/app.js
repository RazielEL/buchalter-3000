'use strict';
const $ = id => document.getElementById(id);
function el(tag, props = {}, ...kids) {
  const n = Object.assign(document.createElement(tag), props);
  n.append(...kids.filter(k => k != null));
  return n;
}
async function api(method, url, body) {
  const opt = { method, headers: { 'X-Buchalter': '1' } };
  if (body instanceof FormData) opt.body = body;
  else if (body) { opt.body = JSON.stringify(body); opt.headers['Content-Type'] = 'application/json'; }
  let res;
  try { res = await fetch(url, opt); } catch { throw new Error(t('Brak połączenia z serwerem.')); }
  if (res.status === 401) { await login(); return api(method, url, body); }  // po zalogowaniu ponawia, więc nic nie ginie
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(data.szablon ? t(data.szablon, data.arg) : t('Coś poszło nie tak.')), { status: res.status, duplikaty: data.duplikaty });
  return data;
}
let loggingIn = null;
function login() {
  return loggingIn ??= new Promise(done => {
    const d = $('login'), form = d.querySelector('form');
    $('password').value = ''; $('lerror').textContent = '';
    d.oncancel = e => e.preventDefault();
    d.onclose = () => { if (loggingIn) d.showModal(); };
    form.onsubmit = async e => {
      e.preventDefault(); $('lerror').textContent = '';
      try { await api('POST', '/api/logowanie', { haslo: $('password').value }); }
      catch (err) { $('lerror').textContent = err.message; $('password').select(); return; }
      loggingIn = null; d.close(); done();
    };
    d.showModal(); $('password').focus();
  });
}
let toastTimer;
function toast(text, ms = 3500) {
  $('toast').textContent = text; $('toast').hidden = false;
  clearTimeout(toastTimer); if (ms) toastTimer = setTimeout(() => $('toast').hidden = true, ms);
}
const guard = fn => async (...a) => { try { return await fn(...a); } catch (e) { toast(e.message, 6000); } };

// Zwraca wartość przycisku albo null. Z polem tekstowym: wpisany tekst.
function ask(text, buttons, input) {
  return new Promise(done => {
    const d = $('dialog');
    $('dtext').textContent = text;
    $('dinput').hidden = input === undefined; $('dinput').value = input || '';
    $('dbuttons').replaceChildren(
      el('button', { type: 'button', textContent: t('Anuluj'), onclick: () => d.close('') }),
      ...buttons.map(([label, value, cls]) => el('button', { textContent: label, value, className: cls || 'primary' })));
    d.returnValue = '';
    d.onclose = () => done(!d.returnValue ? null : input === undefined ? d.returnValue : $('dinput').value.trim() || null);
    d.showModal();
    if (input !== undefined) $('dinput').select();
  });
}
const isExcel = n => /\.xls[xm]?$/.test(n);
const isZip = n => n.endsWith('.zip');
const titleOf = e => e.tytul || (e.archiwum ? e.nazwa || t('Bez opisu') : t('Do opisania'));
const sizeOf = b => b < 1000 ? b + ' B' : b < 1e6 ? Math.round(b / 1e3) + ' kB' : b < 1e9 ? (b / 1e6).toFixed(1) + ' MB' : (b / 1e9).toFixed(1) + ' GB';
const photoUrl = (e, name, size, bin, page = 1) => `/api/wpisy/${e.id}/zdjecia/${name}?r=${size}&strona=${page}&v=${e.v}${bin ? '&kosz' : ''}`;

// ---- widoki ----
let back = '#/wszystkie', editor = null, turn = 0;
function route() {
  const [view, ...rest] = location.hash.slice(2).split('/');
  return { view: view || 'wszystkie', arg: decodeURIComponent(rest.join('/')) };
}
const LONG = { day: 'numeric', month: 'long', year: 'numeric' };
const nice = (day, opt = LONG) => new Date(day.slice(0, 10) + 'T12:00').toLocaleDateString(lang === 'pl' ? 'pl-PL' : lang === 'en' ? navigator.languages.find(l => l.startsWith('en')) || 'en-US' : lang, opt);
const folderHash = path => '#/folder/' + encodeURIComponent(path);

// ---- osoby: lista jest wspólna, a wybór osoby pamięta przeglądarka ----
const COLORS = ['#2f7dd1', '#d9487d', '#e08a1e', '#7a57c9', '#1f9d8a', '#c0432f', '#6b8e23', '#7d6b5d'];
let people = [], me = null;  // me: id, '' = nie podpisuj, null = jeszcze nie wybrano
try { me = localStorage.getItem('osoba'); } catch {}
function setMe(id) { me = id; try { localStorage.setItem('osoba', id); } catch {} }
const personOf = id => people.find(p => p.id === id);
function dot(person) { const d = el('i', { className: 'dot' }); d.style.background = person.kolor; return d; }

function drawSide(s) {
  people = s.osoby;
  document.body.classList.toggle('dups', s.duplikaty > 0);  // na telefonie menu jest schowane, więc kropka przy ☰
  const r = route(), here = location.hash || '#/wszystkie';
  const link = (hash, name, n, hot, depth = 0) => {
    const a = el('a', { href: hash, className: hash === here || hash === '#/ustawienia' && r.view === 'ustawienia' ? 'on' : '' },
      el('span', { textContent: name }), el('span', { className: 'n' + (hot && n ? ' hot' : ''), textContent: n }));
    a.style.paddingLeft = 10 + depth * 18 + 'px';
    return a;
  };
  $('side').replaceChildren(
    link('#/opisac', t('Do opisania'), s.opisac, true), link('#/wszystkie', t('Wszystkie'), s.wszystkie),
    s.duplikaty || r.view === 'duplikaty' ? link('#/duplikaty', '⚠️ ' + t('Duplikaty'), s.duplikaty, true) : '', el('hr'),
    ...s.foldery.map(f => { const p = f.sciezka.split('/'); return link(folderHash(f.sciezka), '📁 ' + p.at(-1), f.ile, false, p.length - 1); }),
    el('button', { textContent: r.view === 'folder' ? t('+ Podfolder') : t('+ Folder'), onclick: guard(newFolder) }),
    ...(people.length ? [el('hr'), ...people.map(p => { const a = link('#/osoba/' + p.id, p.nazwa, p.ile); a.prepend(dot(p)); return a; })] : []),
    el('hr'), link('#/archiwum', t('Archiwum'), s.archiwum), link('#/kosz', t('Kosz'), s.kosz), link('#/ustawienia', t('Ustawienia'), ''));
}
async function newFolder() {
  const r = route(), parent = r.view === 'folder' ? r.arg : '';
  const name = await ask(parent ? t('Nowy folder w „{0}”', parent) : t('Nowy folder'), [[t('Utwórz'), 'ok']], '');
  if (!name) return;
  const path = (parent ? parent + '/' : '') + name;
  await api('POST', '/api/foldery', { sciezka: path });
  location.hash = folderHash(path);
}

let merge = null;  // łączenie: { ids: wybrane wpisy, from: czy zaczęte w otwartym wpisie }; przeżywa szukanie i zmianę folderu
async function drawList(merging = false) {
  const r = route(), q = $('q').value.trim(), mine = ++turn;
  const s = await api('GET', '/api/lista?' + new URLSearchParams({ widok: r.view, folder: r.arg, osoba: r.arg, q }));
  if (mine !== turn) return;
  drawSide(s);
  const bin = r.view === 'kosz';
  const store = r.view === 'archiwum';
  const name = q ? (store ? t('Archiwum') + ': ' + q : t('Wyniki: {0}', q)) : { opisac: t('Do opisania'), archiwum: t('Archiwum'), kosz: t('Kosz'), folder: r.arg.replaceAll('/', ' / '), osoba: personOf(r.arg)?.nazwa }[r.view] || t('Wszystkie');
  const bar = el('div', { className: 'bar' }, el('h1', { textContent: name }));
  if (r.view === 'folder' && !q) bar.append(
    el('button', { textContent: t('Zmień nazwę'), onclick: guard(async () => {
      const parts = r.arg.split('/'), fresh = await ask(t('Nowa nazwa folderu'), [[t('Zapisz'), 'ok']], parts.at(-1));
      if (!fresh || fresh === parts.at(-1)) return;
      const path = [...parts.slice(0, -1), fresh].join('/');
      await api('PUT', '/api/foldery', { sciezka: r.arg, nowa: path });
      location.hash = folderHash(path);
    }) }),
    el('button', { textContent: t('Usuń folder'), className: 'danger', onclick: guard(async () => {
      await api('DELETE', '/api/foldery?sciezka=' + encodeURIComponent(r.arg));
      location.hash = '#/wszystkie';
    }) }));
  const empty = q ? t('Nic nie znalazłem. Spróbuj krótszego słowa.') : { opisac: t('Wszystko opisane.'), archiwum: t('Tu trzymasz rzeczy na wszelki wypadek. Dodaj plik, także ZIP, albo otwórz wpis i kliknij „Do archiwum”.'), kosz: t('Kosz jest pusty.'), folder: t('Ten folder jest pusty.') }[r.view] || t('Dodaj pierwsze zdjęcie albo PDF przyciskiem „+ Dodaj”.');
  // Łączenie: po włączeniu klik w kartę wybiera ją zamiast otwierać; numer to kolejność stron.
  const mergeBar = el('div', { className: 'row' });
  const drawMerge = () => {
    const picked = merge?.ids;
    $('main').classList.toggle('merging', !!merge);
    mergeBar.replaceChildren(...(!merge ? [el('button', { textContent: t('Połącz wpisy'), onclick: () => { merge = { ids: [] }; drawMerge(); } })] : [
      el('span', { textContent: t('Klikaj w kolejności stron') }),
      el('button', { textContent: t('Gotowe'), onclick: () => { merge = null; show(); } }),
      el('button', { className: 'primary', disabled: picked.length < 2, textContent: t('Połącz ({0})', picked.length), onclick: guard(async () => {
        const done = await api('POST', '/api/polacz', { wpisy: picked }), { from } = merge;
        toast(t('Połączono')); merge = { ids: [] };
        if (from) { $('q').value = ''; location.hash = '#/wpis/' + done.id; return; }
        await drawList(true);  // zostaje na liście, żeby od razu łączyć następne
      }) })]));
    for (const c of $('main').querySelectorAll('.card')) {
      const n = picked ? picked.indexOf(c.dataset.id) + 1 : 0;
      c.classList.toggle('picked', n > 0); c.dataset.n = n || '';
      const im = c.querySelector('img');
      if (picked && im?.src.includes('r=mini')) im.src = im.src.replace('r=mini', 'r=duze');  // żeby dało się przeczytać strony
    }
  };
  if (!bin && (merge || s.wpisy.length > 1)) bar.append(mergeBar);
  if (bin && !q && s.wpisy.length) bar.append(el('button', { className: 'danger', textContent: t('Opróżnij kosz'), onclick: guard(async () => {
    if (!await ask(t('Usunąć na zawsze wszystko z kosza ({0})? Tego nie da się cofnąć.', s.wpisy.length), [[t('Usuń na zawsze'), 'ok']])) return;
    await api('DELETE', '/api/kosz', { wpisy: s.wpisy.map(e => e.id) }); show();
  }) }));
  const card = e => {
    const c = cardOf(e);
    c.dataset.id = e.id;
    c.addEventListener('click', ev => {
      if (!merge) return;
      ev.preventDefault();
      merge.ids = merge.ids.includes(e.id) ? merge.ids.filter(x => x !== e.id) : [...merge.ids, e.id];
      drawMerge();
    });
    return c;
  };
  const cardOf = e =>
    el('a', { className: 'card' + (e.do_opisania ? ' todo' : ''), href: `#/${bin ? 'usuniety' : 'wpis'}/${e.id}` },
      e.podglad ? el('pre', { textContent: e.podglad }) : e.zdjecia.length ? el('img', { src: photoUrl(e, e.zdjecia[0], 'mini', bin), alt: '', loading: 'lazy', className: e.zdjecia[0].endsWith('.pdf') ? 'pdf' : '' }) : null,
      el('div', {}, el('strong', { textContent: titleOf(e) }), e.na_zdjeciu ? el('p', { className: 'seen', textContent: t('W pliku: {0}', e.na_zdjeciu) }) : e.skrot ? el('p', { textContent: e.skrot }) : null,
        el('small', {}, ...(personOf(e.autor) ? [dot(personOf(e.autor)), personOf(e.autor).nazwa + ' · '] : []), [e.archiwum && !store && t('Archiwum'), nice(e.data), e.folder, e.zdjecia.some(n => n.endsWith('.pdf')) && 'PDF', e.zdjecia.some(n => n.endsWith('.txt')) && 'TXT', e.zdjecia.some(isExcel) && 'Excel', e.zdjecia.some(isZip) && 'ZIP', e.zdjecia.length > 1 && t('Pliki: {0}', e.zdjecia.length)].filter(Boolean).join(' · '))));
  const out = [];
  let month, grid;
  for (const e of s.wpisy) {
    const m = q ? 'wyniki' : e.data.slice(0, 7);  // wyniki są wg trafności, więc bez miesięcy
    if (m !== month) {
      month = m; grid = el('div', { className: 'grid' });
      if (!q) out.push(el('h2', { className: 'month', textContent: nice(e.data, { month: 'long', year: 'numeric' }) }));
      out.push(grid);
    }
    grid.append(card(e));
  }
  const scroll = $('main').scrollTop;
  $('main').replaceChildren(bar, ...(out.length ? out : [el('p', { className: 'empty', textContent: empty })]));
  drawMerge();
  if (merging) $('main').scrollTop = scroll;
  if (merge?.jump) { merge.jump = false; $('main').querySelector('.picked')?.scrollIntoView({ block: 'center' }); }
}

async function drawTwins() {
  const mine = ++turn;
  const [s, { grupy }] = await Promise.all([api('GET', '/api/lista?widok=opisac'), api('GET', '/api/duplikaty')]);
  if (mine !== turn) return;
  drawSide(s);
  const card = e => {
    const many = e.zdjecia.length > 1;
    return el('div', { className: 'card' }, el('a', { href: '#/wpis/' + e.id },
      e.plik in e.teksty ? el('pre', { textContent: e.teksty[e.plik].slice(0, 1500) }) : el('img', { src: photoUrl(e, e.plik, 'duze'), alt: '', loading: 'lazy' }),
      el('div', {}, el('strong', { textContent: titleOf(e) }), e.skrot ? el('p', { textContent: e.skrot }) : null,
        el('small', { textContent: [e.archiwum && t('Archiwum'), nice(e.data), e.folder, personOf(e.autor)?.nazwa, many && t('Plik {0} z {1}', e.zdjecia.indexOf(e.plik) + 1, e.zdjecia.length)].filter(Boolean).join(' · ') }))),
    el('button', { className: 'danger', textContent: many ? t('Ten plik do kosza') : t('Do kosza'), onclick: guard(async () => {
      await api('DELETE', `/api/wpisy/${e.id}` + (many ? '/zdjecia/' + e.plik : '')); toast(t('Przeniesiono do kosza')); show();
    }) }));
  };
  $('main').replaceChildren(el('div', { className: 'bar' }, el('h1', { textContent: t('Duplikaty') })),
    ...(grupy.length ? grupy.map(g => el('section', { className: 'twins' },
      el('div', { className: 'bar' }, el('h2', { textContent: g.rodzaj === 'plik' ? t('Ten sam plik') : t('Bardzo podobny tekst') }),
        el('button', { textContent: t('To nie duplikat'), onclick: guard(async () => {
          await api('POST', '/api/duplikaty', { pliki: g.wpisy.map(e => [e.id, e.plik]) }); show();
        }) })),
      el('div', { className: 'grid' }, ...g.wpisy.map(card)))) : [el('p', { className: 'empty', textContent: t('Nie ma duplikatów.') })]));
}

async function drawSettings(tab) {
  const mine = ++turn;
  const [s, state, opts] = await Promise.all([api('GET', '/api/lista?widok=opisac'), api('GET', '/api/sesja'), api('GET', '/api/ustawienia')]);
  if (mine !== turn) return;
  drawSide(s);
  const field = (id, label, auto) => [el('label', { htmlFor: id, textContent: label }), el('input', { id, type: 'password', autocomplete: auto, required: true })];
  const error = el('p', { className: 'error' });
  error.setAttribute('role', 'alert');
  const pickLang = el('select', { id: 'lang' }, ...Object.entries(LANGS).map(([value, name]) => el('option', { value, textContent: name })));
  pickLang.value = lang;
  pickLang.onchange = () => {
    lang = pickLang.value;
    try { localStorage.setItem('jezyk', lang); } catch {}
    applyLang(); show();
  };
  const info = el('p'), toggle = el('button', { type: 'button', className: 'switch' }, el('span', { textContent: t('Szukaj też w tekście ze zdjęć') }), el('i'));
  toggle.setAttribute('role', 'switch');
  const langBox = el('div', { className: 'langs' });
  const langName = tag => { try { return new Intl.DisplayNames([lang], { type: 'language' }).of(tag); } catch { return tag; } };
  const drawLangs = o => {
    langBox.hidden = !o.ocr;  // wyłączone = niewidoczne
    if (!o.ocr) return;
    const add = el('select', {}, el('option', { value: '', textContent: t('+ Dodaj język…') }),
      ...o.do_pobrania.map(l => ({ ...l, name: langName(l.jezyk) })).sort((a, b) => a.name.localeCompare(b.name, lang))
        .map(l => el('option', { value: l.kod, textContent: `${l.name} (${l.mb} MB)` })));
    add.setAttribute('aria-label', t('+ Dodaj język…'));
    add.onchange = guard(async () => {
      add.disabled = true; toast(t('Pobieram język…'), 0);
      try { const fresh = await api('POST', '/api/jezyki-ocr', { kod: add.value }); toast(t('Dodano język. Czytam zdjęcia od nowa.')); if (mine === turn) drawOcr(fresh); }
      finally { add.disabled = false; add.value = ''; }
    });
    langBox.replaceChildren(el('label', { textContent: t('Języki na zdjęciach') }), el('div', { className: 'row' }, ...o.jezyki.map(l => {
      const chip = el('span', { className: 'chip', textContent: langName(l.jezyk) });
      if (!l.staly) {
        const x = el('button', { type: 'button', textContent: '×', onclick: guard(async () => drawOcr(await api('DELETE', '/api/jezyki-ocr?kod=' + l.kod))) });
        x.setAttribute('aria-label', t('Usuń język: {0}', langName(l.jezyk))); chip.append(x);
      }
      return chip;
    })), add, el('p', { textContent: t('Dodaj tylko te, których używasz: każdy język spowalnia czytanie. Pliki pochodzą z GitHuba projektu Tesseract.') }));
  };
  let shownLangs = '', ocrTimer;
  const drawOcr = o => {
    const key = JSON.stringify([o.ocr, o.jezyki]);  // odświeżanie postępu nie zamyka otwartej listy
    if (key !== shownLangs) { shownLangs = key; drawLangs(o); }
    clearTimeout(ocrTimer);
    toggle.setAttribute('aria-checked', o.ocr); toggle.disabled = !o.ocr_dostepny;
    info.textContent = !o.ocr_dostepny ? t('Na tym serwerze nie ma programu tesseract.') : !o.ocr ? t('Notatki zostają bez zmian. Zdjęcia nie opuszczają serwera.')
      : o.odczytane < o.zdjecia ? t('Czytam zdjęcia: {0} z {1}…', o.odczytane, o.zdjecia) : t('Gotowe. Odczytane zdjęcia: {0}.', o.zdjecia);
    if (o.ocr && o.odczytane < o.zdjecia) ocrTimer = setTimeout(async () => {
      if (mine !== turn) return;
      try { const fresh = await api('GET', '/api/ustawienia'); if (mine === turn) drawOcr(fresh); } catch {}
    }, 2000);
  };
  toggle.onclick = guard(async () => {
    toggle.disabled = true;
    try { drawOcr(await api('PUT', '/api/ustawienia', { ocr: toggle.getAttribute('aria-checked') !== 'true' })); } finally { toggle.disabled = false; }
  });
  drawOcr(opts);
  const form = el('form', { className: 'settings' },
    el('p', { textContent: state.haslo ? t('Jedno hasło dla wszystkich. Zmiana wyloguje pozostałe urządzenia.') : t('Hasło nie jest ustawione. Teraz każdy w Twojej sieci może tu wejść.') }),
    ...(state.haslo ? field('old', t('Obecne hasło'), 'current-password') : []),
    ...field('new1', t('Nowe hasło (min. 4 znaki)'), 'new-password'), ...field('new2', t('Powtórz nowe hasło'), 'new-password'), error,
    el('div', { className: 'row' }, el('button', { className: 'primary', textContent: state.haslo ? t('Zmień hasło') : t('Ustaw hasło') }),
      state.haslo ? el('button', { type: 'button', textContent: t('Wyloguj'), onclick: guard(async () => { await api('POST', '/api/wyloguj'); location.reload(); }) }) : null));
  form.onsubmit = async e => {
    e.preventDefault(); error.textContent = '';
    if ($('new1').value !== $('new2').value) { error.textContent = t('Nowe hasła się różnią.'); return; }
    try { await api('PUT', '/api/haslo', { obecne: $('old')?.value, nowe: $('new1').value }); }
    catch (err) { error.textContent = err.message; return; }
    toast(t('Hasło zapisane')); show();
  };
  const device = el('div', { className: 'settings' }, el('label', { htmlFor: 'lang', textContent: t('Język') }), pickLang);
  const users = el('div', { className: 'settings' });
  if (people.length) {
    const mePick = el('select', { id: 'me' }, el('option', { value: '', textContent: t('Nie podpisuj') }), ...people.map(p => el('option', { value: p.id, textContent: p.nazwa })));
    mePick.value = personOf(me) ? me : '';
    mePick.onchange = () => { setMe(mePick.value); toast(t('Zapisano')); };
    device.append(el('label', { htmlFor: 'me', textContent: t('Kto używa tego urządzenia?') }), mePick);
  } else users.append(el('p', { textContent: t('Dodaj domowników, a przy wpisach będzie widać, kto je dodał. Możesz też szukać po imieniu.') }));
  for (const p of people) {
    const color = el('input', { type: 'color', value: p.kolor }), name = el('input', { value: p.nazwa, maxLength: 30, autocomplete: 'off' });
    color.setAttribute('aria-label', t('Kolor: {0}', p.nazwa)); name.setAttribute('aria-label', t('Imię'));
    color.onchange = name.onchange = guard(async () => {
      try { await api('PUT', '/api/osoby/' + p.id, { nazwa: name.value, kolor: color.value }); toast(t('Zapisano')); } finally { show(); }
    });
    const x = el('button', { type: 'button', textContent: '×', onclick: guard(async () => {
      if (!await ask(t('Usunąć osobę „{0}”? Wpisy zostaną, zniknie tylko podpis.', p.nazwa), [[t('Usuń'), 'ok', 'danger']])) return;
      await api('DELETE', '/api/osoby/' + p.id); show();
    }) });
    x.setAttribute('aria-label', t('Usuń: {0}', p.nazwa));
    users.append(el('div', { className: 'person' }, color, name, x));
  }
  users.append(el('button', { type: 'button', textContent: t('+ Dodaj osobę'), onclick: guard(async () => {
    const nazwa = await ask(t('Imię'), [[t('Dodaj'), 'ok']], '');
    if (!nazwa) return;
    const kolor = COLORS.find(c => !people.some(p => p.kolor === c)) || COLORS[people.length % COLORS.length];
    const fresh = await api('POST', '/api/osoby', { nazwa, kolor });
    if (!people.length) setMe(fresh.id);  // pierwsza osoba to zwykle ta przy klawiaturze
    show();
  }) }));
  const tabs = [['', t('To urządzenie'), device], ['uzytkownicy', t('Użytkownicy'), users],
    ['preferencje', t('Preferencje'), el('div', { className: 'settings' }, toggle, info, langBox)], ['haslo', t('Hasło'), form]];
  const open = tabs.find(([id]) => id === tab) || tabs[0];
  const nav = el('nav', { className: 'tabs' }, ...tabs.map(x => {
    const a = el('a', { href: '#/ustawienia' + (x[0] && '/' + x[0]), textContent: x[1] });
    if (x === open) a.setAttribute('aria-current', 'page');
    return a;
  }));
  nav.setAttribute('aria-label', t('Ustawienia'));
  $('main').replaceChildren(el('div', { className: 'bar' }, el('h1', { textContent: t('Ustawienia') })), nav, open[2]);
}

const fileName = (e, n, bin) => el('div', { className: 'filename' }, el('strong', { textContent: e.nazwy[n] ? e.nazwy[n] + n.slice(n.indexOf('.')) : n }),
  el('a', { href: photoUrl(e, n, 'org', bin), download: '', textContent: t('Pobierz') }));
function drawZip(e, n, bin) {
  const { pliki, ile, bajty } = e.spisy[n];
  return [fileName(e, n, bin), el('div', { className: 'sheets zip' },
    el('p', { textContent: t('Pliki: {0}', ile) + ' · ' + sizeOf(bajty) }),
    el('table', {}, ...pliki.map(([name, size]) => el('tr', {}, el('td', { textContent: name }), el('td', { className: 'num', textContent: sizeOf(size) })))),
    ile > pliki.length ? el('p', { textContent: '…' }) : null)];
}
function drawSheets(e, n, bin) {
  const sheets = e.arkusze[n];
  return [fileName(e, n, bin),
    sheets.length ? el('div', { className: 'sheets' }, ...sheets.flatMap(s => [
      sheets.length > 1 ? el('h4', { textContent: s.nazwa }) : null,
      el('table', {}, ...s.wiersze.map(row => el('tr', {}, ...row.map(v => el('td', { textContent: v, className: /^-?\d+(\.\d+)?$/.test(v) ? 'num' : '' }))))),
      s.wiecej ? el('p', { textContent: t('To tylko początek arkusza. Całość jest w pobranym pliku.') }) : null]))
      : el('p', { className: 'sheets', textContent: t('Nie da się pokazać podglądu, ale plik jest zapisany i można go pobrać.') })];
}

async function drawEntry(id, bin) {
  const mine = ++turn;
  const [e, s] = await Promise.all([api('GET', `/api/wpisy/${id}${bin ? '?kosz' : ''}`), api('GET', '/api/lista?widok=opisac')]);
  if (mine !== turn) return;
  drawSide(s);
  const text = el('textarea', { value: e.tekst, readOnly: bin, placeholder: t('Co jest na zdjęciu?\nPierwsza linia to tytuł, np. Chleb – pieczenie') });
  text.setAttribute('aria-label', t('Notatka'));
  const saved = el('span', { id: 'saved' });
  const photos = el('div', { className: 'photos' });
  const drawPhotos = now => {
    photos.replaceChildren(...now.zdjecia.map(n => {
      const pdf = n.endsWith('.pdf');
      const txt = n.endsWith('.txt') || isExcel(n) || isZip(n);
      const pages = isExcel(n) ? drawSheets(now, n, bin) : isZip(n) ? drawZip(now, n, bin) : txt ? [el('pre', { textContent: now.teksty[n] })] : Array.from({ length: pdf ? now.strony[n] : 1 }, (_, i) => el('a', { href: photoUrl(now, n, pdf ? 'org' : 'duze', bin), target: '_blank', title: t('Otwórz w pełnym rozmiarze') },
        el('img', { loading: i ? 'lazy' : 'eager', className: i ? 'page' : '', src: photoUrl(now, n, 'duze', bin, i + 1), alt: t('Zdjęcie {0}', pdf ? `${n} (${i + 1})` : n) })));
      const turn = el('button', { textContent: '↻', title: t('Obróć'), onclick: guard(async () => drawPhotos(await api('POST', `/api/wpisy/${id}/obroc`, { plik: n }))) });
      turn.setAttribute('aria-label', t('Obróć'));
      const many = now.zdjecia.length > 1;
      return el('div', { className: txt ? 'file txt' : 'file' }, ...pages, bin ? null : el('div', { className: 'filebar' }, txt ? null : turn, many ? el('button', { textContent: t('Wydziel'), onclick: guard(async () => {
        if (!await ed.flush()) return;
        drawPhotos(await api('POST', `/api/wpisy/${id}/rozdziel`, { plik: n })); toast(t('Wydzielono do osobnego wpisu'));
        drawSide(await api('GET', '/api/lista?widok=opisac'));
      }) }) : null, many ? el('button', { className: 'danger', textContent: t('Usuń'), onclick: guard(async () => {
        drawPhotos(await api('DELETE', `/api/wpisy/${id}/zdjecia/${n}`)); toast(t('Przeniesiono do kosza'));
        drawSide(await api('GET', '/api/lista?widok=opisac'));
      }) }) : null));
    }));
    splitAll.hidden = now.zdjecia.length < 3;
  };
  const splitAll = el('button', { hidden: true, textContent: t('Rozdziel wszystko'), onclick: guard(async () => {
    if (!await ask(t('Zrobić z każdego pliku osobny wpis? Notatka zostanie przy pierwszym.'), [[t('Rozdziel'), 'ok']]) || !await ed.flush()) return;
    await api('POST', `/api/wpisy/${id}/rozdziel`, {}); location.hash = '#/opisac';
  }) });
  let ed;
  drawPhotos(e);
  const bar = el('div', { className: 'bar' }, el('button', { textContent: t('← Wróć'), onclick: () => location.hash = back }), saved, el('span', { style: 'flex:1' }));
  const tools = el('div', { className: 'row' });
  $('main').replaceChildren(bar, el('div', { className: 'entry' }, photos, el('div', { className: 'side' }, text, tools)));

  if (bin) {
    tools.append(
      el('button', { textContent: t('Przywróć'), className: 'primary', onclick: guard(async () => { await api('POST', `/api/wpisy/${id}/przywroc`); back = '#/wszystkie'; location.hash = '#/wpis/' + id; }) }),
      el('button', { textContent: t('Usuń na zawsze'), className: 'danger', onclick: guard(async () => {
        if (!await ask(t('Usunąć zdjęcia i notatkę na zawsze? Tego nie da się cofnąć.'), [[t('Usuń na zawsze'), 'ok']])) return;
        await api('DELETE', `/api/wpisy/${id}?na_zawsze`); location.hash = '#/kosz';
      }) }));
    return;
  }

  // Zapis automatyczny: jeden naraz, zawsze z ostatnią treścią.
  let base = e.tekst, timer, running = null, conflict = false;
  ed = editor = {
    dirty: () => text.value !== base,
    flush() {
      clearTimeout(timer);
      if (running) return running.then(() => ed.flush());
      if (conflict || !ed.dirty()) return Promise.resolve(!conflict);
      const value = text.value;
      saved.className = ''; saved.textContent = t('Zapisuję…');
      running = api('PUT', '/api/wpisy/' + id, { tekst: value, baza: base })
        .then(() => { base = value; saved.textContent = t('Zapisano'); return true; }, err => {
          saved.className = 'bad'; conflict = err.status === 409;
          saved.textContent = conflict ? t('Zmienione w innym oknie. Skopiuj tekst i odśwież stronę.') : t('Nie zapisano: {0}', err.message);
          if (!conflict) timer = setTimeout(() => ed.flush(), 5000);
          return false;
        }).finally(() => running = null);
      return running;
    }
  };
  text.oninput = () => { clearTimeout(timer); timer = setTimeout(() => ed.flush(), 700); };

  const pick = el('select', {}, el('option', { value: '', textContent: t('Bez folderu') }),
    ...s.foldery.map(f => el('option', { value: f.sciezka, textContent: f.sciezka.replaceAll('/', ' / ') })), el('option', { value: '\n', textContent: t('+ Nowy folder…') }));
  pick.setAttribute('aria-label', t('Folder')); pick.value = e.folder;
  let folder = e.folder;
  pick.onchange = guard(async () => {
    try {
      let to = pick.value;
      if (to === '\n') {
        to = await ask(t('Nowy folder (podfolder: Kuchnia/Chleb)'), [[t('Utwórz'), 'ok']], '');
        if (!to) return;
        await api('POST', '/api/foldery', { sciezka: to });
        pick.lastChild.before(el('option', { value: to, textContent: to.replaceAll('/', ' / ') }));
      }
      await api('PUT', '/api/wpisy/' + id, { folder: to });
      folder = to; saved.className = ''; saved.textContent = t('Przeniesiono');
      drawSide(await api('GET', '/api/lista?widok=opisac'));
    } finally { pick.value = folder; }
  });
  const when = el('input', { type: 'date', value: e.data.slice(0, 10), title: t('Data') });
  when.setAttribute('aria-label', t('Data'));
  let day = when.value;
  when.onchange = guard(async () => {  // w trakcie wpisywania roku data bywa chwilowo np. 0002
    if (when.value && when.value < '1900') return;
    try {
      if (!when.value) return;
      await api('PUT', '/api/wpisy/' + id, { data: when.value });
      day = when.value; saved.className = ''; saved.textContent = t('Zmieniono datę');
    } finally { when.value = day; }
  });
  const more = el('input', { type: 'file', accept: $('file').accept, multiple: true, hidden: true });
  more.onchange = guard(async () => {
    const files = [...more.files]; more.value = '';
    const send = async (list, force) => {
      const form = new FormData(); for (const f of list) form.append('zdjecia', f);
      if (force) form.append('mimo_to', '1');
      toast(t('Wysyłam…'), 0);
      drawPhotos(await api('POST', `/api/wpisy/${id}/zdjecia`, form)); toast(t('Dołączono'));
    };
    try { await send(files); }
    catch (err) {
      if (!err.duplikaty) throw err;
      const how = await askRepeats([{ files, found: err.duplikaty }]);
      if (how === 'mimo') await send(files, true);
      else if (how === 'nowe') await send(fresh(files, err.duplikaty));
      else if (how) location.hash = how;
    }
  });
  let who = null;
  if (people.length) {
    let author = personOf(e.autor) ? e.autor : '';
    who = el('select', {}, el('option', { value: '', textContent: t('Bez podpisu') }), ...people.map(p => el('option', { value: p.id, textContent: p.nazwa })));
    who.setAttribute('aria-label', t('Dodane przez')); who.title = t('Dodane przez'); who.value = author;
    who.onchange = guard(async () => {
      try {
        await api('PUT', '/api/wpisy/' + id, { autor: who.value });
        author = who.value; saved.className = ''; saved.textContent = t('Zapisano');
        drawSide(await api('GET', '/api/lista?widok=opisac'));
      } finally { who.value = author; }
    });
  }
  // Następny w kolejności listy, potem od początku. Działa też, gdy ten wpis jest już opisany.
  const order = x => [x.data, x.dodano, x.id];
  const after = x => { const a = order(x), b = order(e), i = a.findIndex((v, k) => v !== b[k]); return i >= 0 && a[i] < b[i]; };
  const next = e.archiwum ? null : s.wpisy.find(after) || s.wpisy.find(x => x.id !== id);
  tools.append(...[when, pick, who, more].filter(Boolean), el('button', { textContent: t('+ Dołącz'), onclick: () => more.click() }), splitAll,
    s.wszystkie > 1 ? el('button', { textContent: t('Połącz z innym'), onclick: guard(async () => {
      if (!await ed.flush()) return;
      merge = { ids: [id], from: true, jump: true }; $('q').value = ''; location.hash = '#/wszystkie';
    }) }) : '',
    el('button', { textContent: t('Pobierz wszystko (ZIP)'), onclick: guard(async () => {
      if (await ed.flush()) el('a', { href: `/api/wpisy/${id}/zip`, download: '' }).click();
    }) }),
    el('button', { textContent: e.archiwum ? t('Wyjmij z archiwum') : t('Do archiwum'), onclick: guard(async () => {
      if (!await ed.flush()) return;
      await api('PUT', '/api/wpisy/' + id, { archiwum: !e.archiwum });
      if (e.archiwum) { toast(t('Wyjęto z archiwum')); return show(); }
      toast(t('Przeniesiono do archiwum')); location.hash = e.do_opisania && next ? '#/wpis/' + next.id : back;
    }) }),
    el('button', { textContent: t('Do kosza'), className: 'danger', onclick: guard(async () => {
      if (!await ed.flush()) return;
      await api('DELETE', '/api/wpisy/' + id); editor = null; toast(t('Przeniesiono do kosza'));
      location.hash = e.do_opisania && next ? '#/wpis/' + next.id : back;
    }) }));
  if (next) bar.append(el('button', { textContent: t('Następne do opisania →'), onclick: () => location.hash = '#/wpis/' + next.id }));
  if (matchMedia('(min-width: 761px)').matches) text.focus();
}

let current = location.hash;
const show = guard(async () => {
  const r = route();
  document.body.classList.remove('menu');
  $('main').classList.remove('merging');
  if (/^(wpis|usuniety|ustawienia|kosz|duplikaty)$/.test(r.view)) merge = null;
  if (r.view === 'wpis' || r.view === 'usuniety') return drawEntry(r.arg, r.view === 'usuniety');
  if (r.view === 'ustawienia') return drawSettings(r.arg);
  back = location.hash || '#/wszystkie';
  return r.view === 'duplikaty' ? drawTwins() : drawList();
});
addEventListener('hashchange', async () => {
  const target = location.hash;
  if (target === current) return;
  if (editor && !await editor.flush() && editor.dirty()) {
    if (!await ask(t('Notatka nie jest zapisana. Wyjść i stracić zmiany?'), [[t('Wyjdź'), 'ok', 'danger']])) { history.replaceState(null, '', current); return; }
  }
  editor = null; current = target;
  show();
});
addEventListener('beforeunload', e => { if (editor?.dirty()) { editor.flush(); e.preventDefault(); } });
document.addEventListener('visibilitychange', () => { if (document.hidden) editor?.flush(); });

function applyLang() {
  document.documentElement.lang = lang;
  $('menu').setAttribute('aria-label', t('Foldery')); $('side').setAttribute('aria-label', t('Foldery'));
  $('q').placeholder = t('Szukaj, np. chleb'); $('q').setAttribute('aria-label', t('Szukaj'));
  $('add').textContent = t('+ Dodaj');
  $('password').placeholder = t('Hasło'); $('password').setAttribute('aria-label', t('Hasło'));
  $('login').querySelector('button').textContent = t('Wejdź');
}

// ---- szukanie ----
let qTimer;
$('q').oninput = () => {
  clearTimeout(qTimer);
  qTimer = setTimeout(() => {
    if (/^#\/(wpis|usuniety|kosz|ustawienia|duplikaty)/.test(location.hash)) location.hash = '#/wszystkie'; else show();
  }, 150);
};
$('menu').onclick = () => document.body.classList.toggle('menu');
$('logo').onclick = () => { $('q').value = ''; if (location.hash === '#/wszystkie') show(); };
$('side').addEventListener('click', e => { const a = e.target.closest('a'); if (a) $('q').value = ''; if (a?.matches('.on')) show(); });

// ---- dodawanie ----
const fresh = (files, found) => files.filter((_, i) => !found.some(x => x.pozycja === i));
// Jedno pytanie o wszystkie powtórki naraz. Zwraca 'mimo', 'nowe', adres istniejącego wpisu albo null.
async function askRepeats(groups) {
  $('toast').hidden = true;
  const all = groups.flatMap(g => g.found.map(x => ({ ...x, name: g.files[x.pozycja].name })));
  const lines = all.slice(0, 5).map(x => '• ' + x.name + ' → ' + (!x.id ? t('wybrany dwa razy') : [titleOf(x), nice(x.data), x.archiwum && t('Archiwum'), x.kosz && t('Kosz')].filter(Boolean).join(', ')));
  if (all.length > 5) lines.push('…');
  const there = all.length === 1 && all[0].id ? [[t('Pokaż tamten'), `#/${all[0].kosz ? 'usuniety' : 'wpis'}/${all[0].id}`, 'x']] : [];
  const rest = groups.some(g => g.found.length < g.files.length) ? [[t('Dodaj tylko nowe'), 'nowe']] : [];
  return ask(t('Te pliki już tu są: {0}', all.length) + '\n' + lines.join('\n'), [...there, [t('Dodaj mimo to'), 'mimo', 'x'], ...rest]);
}
const upload = guard(async files => {
  files = [...files].filter(f => f.type.startsWith('image/') || f.type === 'application/pdf' || /\.(hei[cf]|pdf|txt|zip|xls[xm]?)$/i.test(f.name));
  if (!files.length) return toast(t('To nie jest zdjęcie, PDF, Excel, ZIP ani plik TXT.'));
  let groups = [files];
  if (files.length > 1) {
    const how = await ask(t('Wybrane pliki: {0}. To jeden dokument czy osobne rzeczy?', files.length), [[t('Osobne wpisy'), 'osobno', 'x'], [t('Jeden wpis'), 'razem']]);
    if (!how) return;
    if (how === 'osobno') groups = files.map(f => [f]);
  }
  if (people.length && me !== '' && !personOf(me)) {  // raz na urządzenie
    const who = await ask(t('Kto dodaje?'), [...people.map(p => [p.nazwa, p.id]), [t('Nie podpisuj'), '-', 'x']]);
    if (!who) return;
    setMe(who === '-' ? '' : who);
  }
  const r = route(), folder = r.view === 'folder' ? r.arg : '', store = r.view === 'archiwum';  // dodane w Archiwum od razu tam zostaje
  $('add').disabled = true;
  let last, seen = null, done = 0;
  const repeated = [];
  const send = async (group, force) => {
    const form = new FormData();
    form.append('folder', folder); form.append('autor', people.length ? me : ''); for (const f of group) form.append('zdjecia', f, f.name || 'zdjecie.jpg');
    if (store) form.append('archiwum', '1');
    if (force) form.append('mimo_to', '1');
    last = await api('POST', '/api/wpisy', form); done++;
  };
  try {
    for (const [i, files] of groups.entries()) {
      toast(groups.length > 1 ? t('Wysyłam {0} z {1}…', i + 1, groups.length) : t('Wysyłam…'), 0);
      try { await send(files); }
      catch (e) { if (!e.duplikaty) throw e; repeated.push({ files, found: e.duplikaty }); }
    }
    if (repeated.length) {
      const how = await askRepeats(repeated);
      if (how === 'mimo' || how === 'nowe') {
        toast(t('Wysyłam…'), 0);
        for (const g of repeated) {
          const list = how === 'mimo' ? g.files : fresh(g.files, g.found);
          if (list.length) await send(list, how === 'mimo');
        }
      } else seen = how;
    }
    if (done) toast(t('Dodano'));
  } catch (e) {
    if (done) throw new Error(t('Dodano {0} z {1}. {2}', done, groups.length, e.message));
    throw e;
  } finally {
    $('add').disabled = false; $('file').value = '';
    if (done || seen) {
      $('q').value = '';
      const to = seen ? seen : groups.length === 1 ? '#/wpis/' + last.id : store ? '#/archiwum' : '#/opisac';
      if (location.hash === to) show(); else location.hash = to;
    }
  }
});
$('add').onclick = () => $('file').click();
$('file').onchange = () => { if ($('file').files.length) upload($('file').files); };
addEventListener('dragover', e => { e.preventDefault(); document.body.classList.add('drop'); });
addEventListener('dragleave', e => { if (!e.relatedTarget) document.body.classList.remove('drop'); });
addEventListener('drop', e => { e.preventDefault(); document.body.classList.remove('drop'); if (e.dataTransfer.files.length) upload(e.dataTransfer.files); });
addEventListener('paste', e => { if (e.clipboardData.files.length) { e.preventDefault(); upload(e.clipboardData.files); } });
applyLang();
show();
