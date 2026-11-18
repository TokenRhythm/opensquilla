#!/usr/bin/env node
// print doc lines around a target line set with the cited filename list (for manual qualification of ambiguous bare names)
import fs from 'node:fs';
const doc = fs.readFileSync('analysis/70-cross-module-flows.md', 'utf8').split('\n');
const want = [89, 124, 163, 165, 302, 411, 462, 570, 612, 666, 697, 747, 749, 750, 767, 775, 783, 785, 826, 829, 850, 878, 883, 915, 921, 926];
for (const n of want) {
  const line = doc[n - 1] || '';
  console.log(`\n### L${n}\n${line}`);
}
