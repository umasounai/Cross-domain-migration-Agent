import { Lexer } from '../vendor/marked/marked.esm.js';

// Use the Markdown lexer for syntax, then construct a small allowlist of DOM
// elements. Model-provided HTML and attributes are never inserted as markup.
const decoder = document.createElement('textarea');
function text(value = '') {
    decoder.innerHTML = String(value ?? '').replace(/</g, '&lt;');
    return decoder.value;
}
function element(tag, className) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    return node;
}
function sourceLink(href, title, content) {
    let url;
    try { url = new URL(text(href)); } catch { return content; }
    if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password) return content;
    const link = element('a');
    link.href = url.href;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.title = text(title) || url.href;
    link.append(content);
    // RSS redirect URLs are often hundreds of characters. Keep the destination
    // intact while using its host as the label for otherwise bare URLs.
    if (/^(?:https?:\/\/|www\.)/i.test(link.textContent.trim())) {
        link.textContent = `查看来源 · ${url.hostname.replace(/^www\./, '')}`;
    }
    return link;
}
function inline(source, parsedTokens = null) {
    // Some saved replies put a newline between [label] and (URL). Repair only
    // paragraph/list text; fenced code and inline code remain literal.
    const repaired = source.replace(/(`+)[\s\S]*?\1|(\[[^\]\n]+\])[ \t]*\n[ \t]*(\(https?:\/\/[^\s<>]+\))/g,
        (match, code, label, destination) => code ? match : label + destination);
    const tokens = repaired === source && parsedTokens ? parsedTokens : Lexer.lexInline(repaired, { gfm: true, breaks: true });
    const result = document.createDocumentFragment();
    for (const token of tokens) {
        switch (token.type) {
            case 'strong': case 'em': case 'del': {
                const node = element(token.type);
                node.append(inline(token.text, token.tokens)); result.append(node); break;
            }
            case 'codespan': {
                const node = element('code'); node.textContent = text(token.text); result.append(node); break;
            }
            case 'link':
                result.append(sourceLink(token.href, token.title, inline(token.text, token.tokens))); break;
            case 'image': {
                // A source may contain Markdown images; provide an explicit link
                // rather than automatically fetching arbitrary remote resources.
                const label = document.createTextNode(`图片：${text(token.text) || '查看图片'}`);
                result.append(sourceLink(token.href, token.title, label)); break;
            }
            case 'br': result.append(element('br')); break;
            case 'html': result.append(document.createTextNode(token.raw)); break;
            default:
                result.append(document.createTextNode(text(token.text ?? token.raw ?? '')));
        }
    }
    return result;
}
function blocks(tokens, target, tight = false) {
    for (const token of tokens) {
        switch (token.type) {
            case 'heading': {
                const node = element(`h${token.depth}`); node.append(inline(token.text, token.tokens)); target.append(node); break;
            }
            case 'paragraph': case 'text': {
                const content = inline(token.text, token.tokens);
                if (tight && token.type === 'text') target.append(content);
                else { const node = element('p'); node.append(content); target.append(node); }
                break;
            }
            case 'list': {
                const list = element(token.ordered ? 'ol' : 'ul');
                if (token.ordered && token.start !== 1) list.start = token.start;
                for (const item of token.items) {
                    const row = element('li');
                    if (item.task) {
                        const box = element('input'); box.type = 'checkbox'; box.disabled = true; box.checked = item.checked;
                        row.append(box, document.createTextNode(' '));
                    }
                    blocks(item.tokens, row, !token.loose);
                    list.append(row);
                }
                target.append(list); break;
            }
            case 'blockquote': {
                const node = element('blockquote'); blocks(token.tokens, node); target.append(node); break;
            }
            case 'code': {
                const pre = element('pre'), code = element('code');
                code.textContent = token.text;
                pre.append(code); target.append(pre); break;
            }
            case 'table': {
                const wrap = element('div', 'message-table'), table = element('table');
                const head = element('thead'), header = element('tr'), body = element('tbody');
                const cell = (value, index, tag) => {
                    const node = element(tag); node.append(inline(value.text, value.tokens));
                    if (['left', 'center', 'right'].includes(token.align[index])) node.style.textAlign = token.align[index];
                    return node;
                };
                token.header.forEach((value, index) => header.append(cell(value, index, 'th')));
                head.append(header);
                for (const values of token.rows) {
                    const row = element('tr'); values.forEach((value, index) => row.append(cell(value, index, 'td'))); body.append(row);
                }
                table.append(head, body); wrap.append(table); target.append(wrap); break;
            }
            case 'hr': target.append(element('hr')); break;
            case 'html': {
                const node = element('p'); node.textContent = token.raw; target.append(node); break;
            }
            case 'space': case 'def': break;
            default: target.append(document.createTextNode(text(token.raw ?? token.text ?? '')));
        }
    }
}

export function renderMessageContent(content) {
    const node = element('div', 'message-body message-richtext');
    try {
        blocks(Lexer.lex(String(content), { gfm: true, breaks: true }), node);
    } catch {
        // Even malformed Markdown should leave the complete response readable.
        node.classList.remove('message-richtext');
        node.textContent = content;
    }
    return node;
}
