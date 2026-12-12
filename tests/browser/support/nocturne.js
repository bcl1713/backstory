import tokens from '@bcl/design-system/tokens.json' with { type: 'json' };
import { expect } from '@playwright/test';
import { contrast } from '../../../static/src/theme-palette.js';

export function color(name, mode = 'dark') {
  const channels = tokens.themes[mode][name].slice(1).match(/../g);
  return 'rgb(' + channels.map(channel => parseInt(channel, 16)).join(', ') + ')';
}

export async function checkContrast(element, property = 'color', minimum = 4.5) {
  const [ink, paper] = await element.evaluate((el, property) => {
    const ink = getComputedStyle(el)[property];
    while (getComputedStyle(el).backgroundColor === 'rgba(0, 0, 0, 0)') el = el.parentElement;
    return [ink, getComputedStyle(el).backgroundColor];
  }, property);
  const hex = rgb => {
    expect(rgb).toMatch(/^rgb\(/);
    return '#' + rgb.match(/\d+/g).map(n => Number(n).toString(16).padStart(2, '0')).join('');
  };
  const ratio = contrast(hex(ink), hex(paper));
  console.log(String(element), property, ink, paper, ratio.toFixed(2));
  expect(ratio).toBeGreaterThanOrEqual(minimum);
}
