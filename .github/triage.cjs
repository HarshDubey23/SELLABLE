const { matchesGlob } = require('node:path').posix;
const rules = JSON.parse(require('node:fs').readFileSync(__dirname + '/labeler.yml', 'utf8'));
const marker = '<!-- sellable-first-pr -->';

module.exports = async ({ github, context }) => {
  const repo = context.repo;
  const { pulls, issues } = github.rest;
  const list = (method, params = {}) => github.paginate(method, { ...repo, per_page: 100, ...params });
  const open = await list(pulls.list, { state: 'open' });
  const labels = await list(issues.listLabelsForRepo);
  for (const name of Object.keys(rules)) {
    if (!labels.some(l => l.name === name)) {
      await issues.createLabel({ ...repo, name, color: name === 'money-path' ? 'b60205' : '0969da' });
    }
  }
  let history;
  for (const pr of open) {
    const target = { ...repo, issue_number: pr.number };
    const files = await list(pulls.listFiles, { pull_number: pr.number });
    const missing = Object.keys(rules).filter(name =>
      !pr.labels.some(l => l.name === name) &&
      files.some(f => rules[name].some(glob => matchesGlob(f.filename, glob))));
    if (missing.length) await issues.addLabels({ ...target, labels: missing });

    if (!pr.user || pr.user.type !== 'User' || pr.user.login === repo.owner ||
        Date.now() - Date.parse(pr.created_at) > 86400000) continue;
    history ??= await list(pulls.list, { state: 'all' });
    if (history.some(p => p.user?.id === pr.user.id && p.number < pr.number)) continue;
    const comments = await list(issues.listComments, { issue_number: pr.number });
    if (comments.some(c => c.user?.login === repo.owner ||
        (c.user?.login === 'github-actions[bot]' && c.body?.includes(marker)))) continue;
    await issues.createComment({ ...target, body: marker +
      '\nThanks for your first pull request! Please run `make ci` locally. For payment changes, include a test showing when the gateway must refuse a purchase.' });
  }
};
