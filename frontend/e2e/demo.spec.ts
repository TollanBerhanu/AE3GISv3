import { expect, test, type Page } from '@playwright/test';

type Role = 'An instructor' | 'A student' | 'The admin';

async function enterAs(page: Page, role: Role) {
  await page.goto('/');
  await page.getByRole('button', { name: role }).click();
  await expect(page.getByText('Topology library')).toBeVisible();
}

/** Open a device's terminal and wait for its prompt. */
async function openTerminal(page: Page, device: string) {
  await page.locator('.react-flow__node', { hasText: device }).last().dblclick();
  await expect(terminal(page)).toContainText('root@');
}

const terminal = (page: Page) => page.locator('.xterm-rows:visible');

async function type(page: Page, line: string) {
  await page.locator('.xterm-helper-textarea').last().focus();
  await page.keyboard.type(`${line}\n`);
}

/** Start the lab: "Resume" when it continues from a saved one. */
async function deploy(page: Page) {
  await page.getByRole('button', { name: /^(Deploy|Resume)$/ }).click();
  await expect(page.getByRole('button', { name: 'Destroy' })).toBeVisible({ timeout: 30_000 });
}

test('a student follows the tutorial and hands in the exercise', async ({ page }) => {
  await enterAs(page, 'A student');
  await page.getByText('Two-Subnet Demo').first().click();
  await deploy(page);

  await page.getByText('First steps: how a packet').first().click();
  const next = page.getByRole('button', { name: 'Next step' });
  for (let step = 1; step <= 5; step++) {
    await next.click();
    await expect(page.getByText(step < 5 ? `${step} of 5 steps run` : 'All 5 steps run')).toBeVisible();
    await expect(page.getByText('running', { exact: true })).toHaveCount(0);
  }

  await page.getByText('There is an exercise too').click();
  await page.getByText('Share a page across two subnets').click();
  await page.getByRole('button', { name: 'Start', exact: true }).click();
  await expect(page.getByText('0 of 6 goals met')).toBeVisible();

  await openTerminal(page, 'Host B');
  await type(page, 'cd /srv/site && cat notes.txt');
  await expect(terminal(page)).toContainText('HERON-42');
  await type(page, 'echo hello from B > index.html');
  await type(page, 'python3 -m http.server 8080 &');
  await expect(terminal(page)).toContainText('Serving HTTP');

  // The server outlives a page reload, which finds its terminal again, and the terminal.
  await page.reload();
  await expect(terminal(page)).toContainText('Serving HTTP');
  await page.getByRole('button', { name: 'Close the terminal on Host B' }).click();
  await expect(page.getByRole('tab', { name: /Host B/ })).toHaveCount(0);

  await page.getByRole('button', { name: 'Check my work' }).click();
  await expect(page.getByText('3 of 6 goals met')).toBeVisible();

  const code = page.getByLabel('Answer: Which maintenance code was left on Host B?');
  await code.fill('heron-42');
  await code.press('Enter');
  await expect(page.getByText('4 of 6 goals met')).toBeVisible();

  await page.getByRole('button', { name: 'Submit', exact: true }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('button', { name: /^Submit/ }).click();
  await expect(page.getByText('4 of 6 goals met · submitted')).toBeVisible();
});

test('the keyboard gets into a terminal and out again', async ({ page }) => {
  await enterAs(page, 'A student');
  await page.getByText('Two-Subnet Demo').first().click();
  await expect(page.getByRole('button', { name: 'Destroy' })).toBeVisible(); // from before
  const map = page.locator('.react-flow__minimap');
  await expect(map).toBeVisible();

  await openTerminal(page, 'Host A');
  const input = page.getByRole('textbox', { name: 'Terminal on Host A' });
  await expect(input).toBeFocused();
  await expect(input).toHaveAccessibleDescription(/leaves the terminal/);
  await expect(map).toHaveCount(0); // it would cover the devices
  await page.keyboard.press('Tab'); // the shell's
  await expect(input).toBeFocused();
  await page.keyboard.press('Control+Shift+E');
  const tab = page.getByRole('tab', { name: /Host A/ });
  await expect(tab).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(input).toBeFocused();
  await page.keyboard.press('Control+Shift+E');
  await page.keyboard.press('Delete');
  await expect(tab).toHaveCount(0);
  await expect(map).toBeVisible();
});

test('an instructor reads an answer and opens the lab that was handed in', async ({ page }) => {
  await enterAs(page, 'An instructor');
  await page.goto('/?s=lessons');
  await page.getByRole('main').getByRole('button', { name: /to read/ }).click();
  await page.getByText('sam', { exact: true }).click();
  await page.getByPlaceholder('A comment for the student (optional)').fill('And what does the gateway do with it?');
  await page.getByRole('button', { name: 'Met', exact: true }).click();
  await expect(page.getByText('And what does the gateway do with it?')).toBeVisible();

  await page.getByRole('button', { name: 'Open lab' }).click();
  await expect(page).toHaveURL(/\/t\//);
  await deploy(page);
  await page.locator('.react-flow__node', { hasText: 'Subnet B' }).dblclick();
  await openTerminal(page, 'Host B');
  await type(page, 'cat /srv/site/index.html');
  await expect(terminal(page)).toContainText('hello from B');
});

test('an instructor builds a lab, and a new student joins the class and gets it', async ({ page, browser }) => {
  await enterAs(page, 'An instructor');
  await page.getByRole('button', { name: 'New topology', exact: true }).click();
  const palette = page.getByRole('complementary').first();
  for (const [what, button] of [['Site', 'Add site'], ['Subnet', 'Add subnet'], ['Workstation', 'Add device'], ['Router', 'Add device']]) {
    await palette.getByText(what, { exact: true }).click();
    await page.getByRole('dialog').getByRole('button', { name: button, exact: true }).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
  }
  // Nothing selected: the inspector shows the topology itself.
  await page.locator('.react-flow__pane').click({ position: { x: 5, y: 5 } });
  const name = page.getByLabel('Name', { exact: true });
  await name.fill('My first lab');
  await name.press('Enter');
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page).toHaveURL(/\/t\/[0-9a-f]{32}/);
  await deploy(page);

  await page.goto('/?s=mine');
  await page.getByRole('switch', { name: 'Publish My first lab' }).click();
  await page.goto('/?s=students');
  const code = await page.getByRole('main').getByText(/^[a-z0-9]{4}-[a-z0-9]{4}$/).first().innerText();

  const student = await (await browser.newContext()).newPage();
  await student.goto('/login');
  await student.getByRole('tab', { name: 'Join class' }).click();
  await student.getByLabel('Join code').fill(code);
  await student.getByLabel('Choose a username').fill('robin');
  await student.getByLabel('Choose a password').fill('a-long-password');
  await student.getByRole('button', { name: 'Create account' }).click();
  await expect(student.getByText('My first lab')).toBeVisible();
  await expect(student.getByText('Two-Subnet Demo')).toBeVisible();
});

test('the keyboard shows where it is, and the columns keep their width', async ({ page }) => {
  await enterAs(page, 'An instructor');
  await page.getByText('Two-Subnet Demo').first().click();
  const device = page.locator('.react-flow__node').first();
  await expect(device).toBeVisible();

  await page.keyboard.press('ControlOrMeta+k');
  await page.keyboard.type('tutorials');
  await page.keyboard.press('Enter');
  const tutorials = page.getByRole('region', { name: 'Tutorials' });
  await expect(tutorials).toBeFocused();

  await device.focus();
  await expect(device).toHaveCSS('outline-style', 'solid');
  const link = page.locator('.react-flow__edge').first();
  await link.focus();
  await expect(link.locator('.react-flow__edge-interaction')).toHaveCSS('stroke-opacity', '0.3');

  // Less room for a while, as beside the agent panel.
  const width = async () => Math.round((await tutorials.boundingBox())!.width);
  const before = await width();
  await page.setViewportSize({ width: 900, height: 900 });
  await expect.poll(width).toBeLessThan(before);
  await page.setViewportSize({ width: 1440, height: 900 });
  await expect.poll(width).toBe(before);
});

test('the admin adds an instructor, who picks a password of their own', async ({ page, browser }) => {
  await enterAs(page, 'The admin');
  await page.goto('/?s=staff');
  await page.getByRole('button', { name: 'Add staff' }).click();
  await page.getByLabel('Username').fill('morgan');
  await page.getByRole('dialog').getByRole('button', { name: 'Add', exact: true }).click();
  await expect(page.getByText('Account created')).toBeVisible();
  const temporary = await page.getByRole('dialog').locator('code, .font-mono').first().innerText();

  const staff = await (await browser.newContext()).newPage();
  await staff.goto('/login');
  await staff.getByLabel('Username').fill('morgan');
  await staff.getByLabel('Password', { exact: true }).fill(temporary.trim());
  await staff.getByRole('button', { name: 'Sign in', exact: true }).click();
  await staff.getByLabel('Temporary password').fill(temporary.trim());
  await staff.getByLabel('New password').fill('a-long-password');
  await staff.getByRole('button', { name: 'Set password' }).click();
  await expect(staff.getByText('Topology library')).toBeVisible();
  await expect(staff.getByText('Lessons').first()).toBeVisible();
});

test('a student asks for help, hears back, and waits while the class is paused', async ({ page, browser }) => {
  await enterAs(page, 'An instructor');
  await page.goto('/?s=students&live=1');
  const student = await (await browser.newContext()).newPage();
  await enterAs(student, 'A student');
  await student.getByRole('button', { name: 'Ask your instructor for help' }).click();
  await student.getByRole('button', { name: 'Ask for help' }).click();

  const alex = page.getByRole('row', { name: /alex/ });
  await expect(alex.getByText('Asked for help')).toBeVisible({ timeout: 15_000 });
  await alex.getByRole('button', { name: 'Write to alex' }).click();
  await page.keyboard.type('I am coming');
  await page.keyboard.press('Enter');
  await expect(student.getByText('I am coming').first()).toBeVisible({ timeout: 15_000 });
  await expect(alex.getByText('Asked for help')).toHaveCount(0);

  await page.getByRole('button', { name: 'Pause class' }).click();
  const paused = student.getByRole('dialog', { name: 'Your instructor paused the class' });
  await expect(paused).toBeVisible({ timeout: 15_000 });
  await page.getByRole('button', { name: 'Resume' }).click();
  await expect(paused).toHaveCount(0, { timeout: 15_000 });
});
