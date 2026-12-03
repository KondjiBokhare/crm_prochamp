import test from 'node:test';
import assert from 'node:assert/strict';
import { safeInternalPath, safeHttpsUrl, safeBannerImage, safeHexColor } from './safeDisplayUrl.js';
test('banner routes remain internal even with ambiguous encoded path characters', () => {
  assert.equal(safeInternalPath('/products?category=pc'), '/products?category=pc');
  for (const value of ['https://other.example','//evil.example','/%2fevil.example','/\\evil.example','/%255cfoo','/a%0ab','javascript:alert(1)','/a%', '/a/..//evil.example']) assert.equal(safeInternalPath(value), '');
});
test('display links and CSS images reject unsafe schemes, credentials and delimiters', () => {
  assert.equal(safeHttpsUrl('https://carrier.example/track?id=10'), 'https://carrier.example/track?id=10');
  for (const value of ['javascript:alert(1)','data:text/html,x','https://user@evil.example','http://evil.example','https://img.example/a"x','https://img.example/a\\x','//evil.example']) assert.equal(safeBannerImage(value), '');
  assert.equal(safeHexColor('#abcdef','#000000'),'#abcdef');
  assert.equal(safeHexColor('url(https://evil.example)','#000000'),'#000000');
});
