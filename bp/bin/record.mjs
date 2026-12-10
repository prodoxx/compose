// The pure parts of `bp record`: which tabs it watches and the index.md line of one frame.

// Every page tab whose URL holds `sel` and does not match `skip` (a RegExp or null), in the order the browser lists them. Tabs opened
// after `record` starts show up in the next call, so none is pinned and none is brought to the front.
export const recordTabs = (targetInfos, sel, skip) => targetInfos.filter((t) => t.type === 'page' && t.url.includes(sel || '') && !(skip && skip.test(t.url)));

// `HH:MM:SS 003.png [tab id] url | title`: the tab id is the one `bp list` prints, so a frame can be traced to the tab it came from.
export const recordLine = (at, file, t) => `${at.toISOString().slice(11, 19)} ${file} [${t.targetId.slice(0, 8)}] ${t.url.slice(0, 100)} | ${(t.title || '').slice(0, 60)}`;
