import { expect, test, type Locator, type Page } from '@playwright/test';

const email = process.env.PLAYWRIGHT_TEST_EMAIL;
const password = process.env.PLAYWRIGHT_TEST_PASSWORD;

type SelectOption = {
  label: string;
  value: string;
};

async function availableOptions(select: Locator): Promise<SelectOption[]> {
  return select.locator('option').evaluateAll((options) =>
    options
      .filter(
        (option) =>
          !(option as HTMLOptionElement).disabled &&
          (option as HTMLOptionElement).value !== '',
      )
      .map((option) => ({
        label: option.textContent?.trim() ?? '',
        value: (option as HTMLOptionElement).value,
      })),
  );
}

async function chooseAndVerify(
  select: Locator,
  option: SelectOption,
): Promise<void> {
  await select.selectOption(option.value);
  await expect(select).toHaveValue(option.value);
  await select.focus();
  await select.press('Tab');
}

async function chooseProgrammeGroupAndWaitForCycles(
  programGroup: Locator,
  admissionCycle: Locator,
  group: SelectOption,
): Promise<void> {
  const previousCycleOptions = await availableOptions(admissionCycle);
  const previousCycleSignature = JSON.stringify(
    previousCycleOptions.map((option) => option.value),
  );

  await chooseAndVerify(programGroup, group);
  await expect(admissionCycle).toBeEnabled();
  await expect(admissionCycle).toHaveValue('');
  await expect
    .poll(
      () =>
        availableOptions(admissionCycle).then((options) => {
          const signature = JSON.stringify(
            options.map((option) => option.value),
          );
          return options.length > 0 && signature !== previousCycleSignature
            ? signature
            : '';
        }),
      { message: `Admission cycles refresh for ${group.label}` },
    )
    .not.toBe('');
}

async function openRegistrationForm(page: Page): Promise<void> {
  if (!email || !password) {
    throw new Error(
      'Set PLAYWRIGHT_TEST_EMAIL and PLAYWRIGHT_TEST_PASSWORD to a dedicated test account before running this suite.',
    );
  }

  await page.goto('/');
  await page.getByRole('textbox', { name: 'Registered Email' }).fill(email);
  await page.getByRole('textbox', { name: 'Password' }).fill(password);
  await page.getByRole('button', { name: 'Sign In' }).click();
  await expect(page.getByRole('button', { name: 'Sign In' })).toBeHidden();

  await page.goto('/registration-form');
  await expect(page).toHaveURL(/\/registration-form(?:[/?#]|$)/);
  await expect(
    page.getByRole('heading', { name: 'Application Registration' }),
  ).toBeVisible();
  await expect
    .poll(() =>
      page
        .locator('[name="programGroup"] option')
        .evaluateAll((options) => options.length),
    )
    .toBeGreaterThan(1);
}

async function selectEveryIndiaStateAndDistrict(
  country: Locator,
  state: Locator,
  district: Locator,
): Promise<void> {
  await chooseAndVerify(country, { label: 'India', value: 'India' });
  await expect(state).toBeEnabled();

  const states = await availableOptions(state);
  expect(states.length, 'India should have selectable states').toBeGreaterThan(
    0,
  );

  for (const stateOption of states) {
    const previousDistricts = await availableOptions(district);
    await chooseAndVerify(state, stateOption);
    await expect(district).toBeEnabled();

    const previousDistrictSignature = JSON.stringify(
      previousDistricts.map((option) => option.value),
    );
    await expect
      .poll(
        async () => {
          const districts = await availableOptions(district);
          const signature = JSON.stringify(
            districts.map((option) => option.value),
          );
          return districts.length > 0 && signature !== previousDistrictSignature
            ? signature
            : '';
        },
        { message: `District options refresh for ${stateOption.label}` },
      )
      .not.toBe('');

    const districts = await availableOptions(district);
    expect(
      districts.length,
      `Expected districts after selecting ${stateOption.label}`,
    ).toBeGreaterThan(0);

    for (const districtOption of districts) {
      await chooseAndVerify(district, districtOption);
    }
  }
}

async function selectIndianAddress(
  country: Locator,
  state: Locator,
  district: Locator,
): Promise<void> {
  await chooseAndVerify(country, { label: 'India', value: 'India' });
  await chooseAndVerify(state, { label: 'Karnataka', value: 'Karnataka' });

  await expect
    .poll(
      () =>
        availableOptions(district).then((options) =>
          options.some((option) => option.label === 'Bangalore Urban'),
        ),
      { message: 'Bangalore Urban district option becomes available' },
    )
    .toBe(true);

  await chooseAndVerify(district, {
    label: 'Bangalore Urban',
    value: 'Bangalore Urban',
  });
}

test.beforeEach(async ({ page }) => {
  await openRegistrationForm(page);
});

test('all programme, cycle, contact, referral and date-picker options are selectable', async ({
  page,
}) => {
  test.setTimeout(300_000);

  const programGroup = page.locator('[name="programGroup"]');
  const admissionCycle = page.locator('[name="admissionCycle"]');
  const groups = await availableOptions(programGroup);

  expect(groups.length, 'Programme Group should have options').toBeGreaterThan(
    0,
  );

  for (const group of groups) {
    await chooseProgrammeGroupAndWaitForCycles(
      programGroup,
      admissionCycle,
      group,
    );

    const cycles = await availableOptions(admissionCycle);
    expect(
      cycles.length,
      `Admission Cycle should have options for ${group.label}`,
    ).toBeGreaterThan(0);

    for (const cycle of cycles) {
      await chooseAndVerify(admissionCycle, cycle);
    }
  }

  const relationship = page.locator('[name="relationship"]');
  for (const option of await availableOptions(relationship)) {
    await chooseAndVerify(relationship, option);
  }

  const parentWorksAtApf = page.locator('[name="parentWorksAtApf"]');
  for (const value of await parentWorksAtApf.evaluateAll((radios) =>
    radios.map((radio) => (radio as HTMLInputElement).value),
  )) {
    const radio = page.locator(
      `[name="parentWorksAtApf"][value="${value}"]`,
    );
    await radio.check();
    await expect(radio).toBeChecked();
  }

  for (const field of [
    page.locator('[name="otherName"]'),
    page.locator('[name="otherMobno"]'),
    page.locator('[name="otherEmail"]'),
  ]) {
    await expect(field).toBeEnabled();
  }

  const communicationSameAsPermanent = page.locator('input[type="checkbox"]');
  if (await communicationSameAsPermanent.isChecked()) {
    await communicationSameAsPermanent.uncheck();
  }

  for (const selector of ['[name="country"]', '[name="pCountry"]']) {
    const country = page.locator(selector);
    for (const option of await availableOptions(country)) {
      await chooseAndVerify(country, option);
    }
  }

  const referralSource = page.locator('[name="know"]');
  const specify = page.locator('.form_styl1 [role="combobox"]');

  for (const source of await availableOptions(referralSource)) {
    await chooseAndVerify(referralSource, source);
    if ((await specify.count()) === 0) {
      continue;
    }

    await expect(specify).toBeVisible();
    await specify.click();

    const specifyListbox = page.getByRole('listbox');
    const specifyOptionLabels = await specifyListbox
      .getByRole('option')
      .allTextContents();

    for (const [index, optionLabel] of specifyOptionLabels.entries()) {
      const item = specifyListbox.getByRole('option').nth(index);
      await expect(item).toHaveText(optionLabel);
      await item.click();
      await expect(page.locator('.form_styl1')).toContainText(optionLabel);
      if (index < specifyOptionLabels.length - 1) {
        await specify.click();
      }
    }

    await page.keyboard.press('Escape');
  }

  await page.locator('#datepicker').click();
  const datepicker = page.locator('#ui-datepicker-div');
  await expect(datepicker).toBeVisible();

  const year = datepicker.locator('.ui-datepicker-year');
  const years = await availableOptions(year);
  for (const yearOption of years) {
    await chooseAndVerify(year, yearOption);

    const month = datepicker.locator('.ui-datepicker-month');
    for (const monthOption of await availableOptions(month)) {
      await chooseAndVerify(month, monthOption);
    }
  }

  await expect(page.getByRole('button', { name: 'Submit' })).toBeVisible();
});

test('all Indian states and districts can be selected in both addresses', async ({
  page,
}) => {
  test.setTimeout(300_000);

  const communicationSameAsPermanent = page.locator('input[type="checkbox"]');
  if (await communicationSameAsPermanent.isChecked()) {
    await communicationSameAsPermanent.uncheck();
  }

  await selectEveryIndiaStateAndDistrict(
    page.locator('[name="country"]'),
    page.locator('[name="state"]'),
    page.locator('[name="district"]'),
  );
  await selectEveryIndiaStateAndDistrict(
    page.locator('[name="pCountry"]'),
    page.locator('[name="pState"]'),
    page.locator('[name="pDistrict"]'),
  );

  await expect(page.getByRole('button', { name: 'Submit' })).toBeVisible();
});

test('communication address copies from permanent address and can be edited independently', async ({
  page,
}) => {
  const permanentAddress = {
    house: page.locator('[name="houseNo"]'),
    road: page.locator('[name="area"]'),
    country: page.locator('[name="country"]'),
    state: page.locator('[name="state"]'),
    district: page.locator('[name="district"]'),
    city: page.locator('[name="city"]'),
    pin: page.locator('[name="pin"]'),
  };
  const communicationAddress = {
    house: page.locator('[name="building"]'),
    road: page.locator('[name="road"]'),
    country: page.locator('[name="pCountry"]'),
    state: page.locator('[name="pState"]'),
    district: page.locator('[name="pDistrict"]'),
    city: page.locator('[name="pCity"]'),
    pin: page.locator('[name="pPin"]'),
  };

  const copyAddress = page.locator('input[type="checkbox"]');
  if (await copyAddress.isChecked()) {
    await copyAddress.uncheck();
  }

  await permanentAddress.house.fill('10');
  await permanentAddress.road.fill('Test Road');
  await chooseAndVerify(permanentAddress.country, {
    label: 'India',
    value: 'India',
  });
  await chooseAndVerify(permanentAddress.state, {
    label: 'Karnataka',
    value: 'Karnataka',
  });
  await chooseAndVerify(permanentAddress.district, {
    label: 'Bangalore Urban',
    value: 'Bangalore Urban',
  });
  await permanentAddress.city.fill('Bengaluru');
  await permanentAddress.pin.fill('560001');

  await copyAddress.check();
  await expect(copyAddress).toBeChecked();
  for (const field of Object.values(communicationAddress)) {
    await expect(field).toBeDisabled();
  }

  await expect(communicationAddress.house).toHaveValue('10');
  await expect(communicationAddress.road).toHaveValue('Test Road');
  await expect(communicationAddress.country).toHaveValue('India');
  await expect(communicationAddress.state).toHaveValue('Karnataka');
  await expect(communicationAddress.district).toHaveValue('Bangalore Urban');
  await expect(communicationAddress.city).toHaveValue('Bengaluru');
  await expect(communicationAddress.pin).toHaveValue('560001');

  await copyAddress.uncheck();
  for (const field of Object.values(communicationAddress)) {
    await expect(field).toBeEnabled();
  }

  await communicationAddress.city.fill('Mysuru');
  await expect(communicationAddress.city).toHaveValue('Mysuru');
  await expect(permanentAddress.city).toHaveValue('Bengaluru');
  await expect(page.getByRole('button', { name: 'Submit' })).toBeVisible();
});

test('submitting a completed Indian registration starts the application', async ({
  page,
}) => {
  test.setTimeout(60_000);

  const programGroup = page.locator('[name="programGroup"]');
  const admissionCycle = page.locator('[name="admissionCycle"]');
  await chooseProgrammeGroupAndWaitForCycles(programGroup, admissionCycle, {
    label: 'Postgraduate Programme',
    value: 'Postgraduate Program',
  });
  await chooseProgrammeGroupAndWaitForCycles(programGroup, admissionCycle, {
    label: 'Undergraduate Programme',
    value: 'Undergraduate Program',
  });

  const undergraduateCycle = (await availableOptions(admissionCycle)).find(
    (option) => option.label === 'UG Round1 2027 (Bangalore & Bhopal)',
  );
  if (!undergraduateCycle) {
    throw new Error('The UG Round1 2027 admission cycle is not available.');
  }
  await chooseAndVerify(admissionCycle, undergraduateCycle);

  await page.locator('#datepicker').click();
  const datepicker = page.locator('#ui-datepicker-div');
  await expect(datepicker).toBeVisible();
  await datepicker.locator('.ui-datepicker-year').selectOption('2008');
  await datepicker.locator('.ui-datepicker-month').selectOption('7');
  await datepicker
    .locator('td[data-handler="selectDay"] a.ui-state-default')
    .filter({ hasText: /^15$/ })
    .click();
  await expect(page.locator('#datepicker')).toHaveValue('Aug 15,2008');

  await page.locator('[name="motherName"]').fill('Test Mother');
  await page.locator('[name="motherMobno"]').fill('9999999998');
  await page.locator('[name="motherEmail"]').fill('mother@example.com');
  await page.locator('[name="relationName"]').fill('Test Father');
  await page.locator('[name="relationMobno"]').fill('9999999997');
  await page.locator('[name="relationEmail"]').fill('father@example.com');
  await page.locator('[name="parentWorksAtApf"][value="No"]').check();

  await page.locator('[name="houseNo"]').fill('10');
  await page.locator('[name="area"]').fill('Test Road');
  await selectIndianAddress(
    page.locator('[name="country"]'),
    page.locator('[name="state"]'),
    page.locator('[name="district"]'),
  );
  await page.locator('[name="city"]').fill('Bengaluru');
  await page.locator('[name="pin"]').fill('560001');

  const copyAddress = page.locator('input[type="checkbox"]');
  if (await copyAddress.isChecked()) {
    await copyAddress.uncheck();
  }
  await page.locator('[name="building"]').fill('20');
  await page.locator('[name="road"]').fill('Sample Communication Road');
  await selectIndianAddress(
    page.locator('[name="pCountry"]'),
    page.locator('[name="pState"]'),
    page.locator('[name="pDistrict"]'),
  );
  await page.locator('[name="pCity"]').fill('Mysuru');
  await page.locator('[name="pPin"]').fill('570001');

  await chooseAndVerify(page.locator('[name="know"]'), {
    label: 'Digital Platforms/Social Media',
    value: 'Digital Platforms/Social Media',
  });
  const specify = page.locator('.form_styl1 [role="combobox"]');
  await specify.click();
  await page.getByRole('option', { name: 'Instagram', exact: true }).click();
  await expect(page.locator('.form_styl1')).toContainText('Instagram');

  await chooseProgrammeGroupAndWaitForCycles(programGroup, admissionCycle, {
    label: 'Postgraduate Programme',
    value: 'Postgraduate Program',
  });
  await chooseProgrammeGroupAndWaitForCycles(programGroup, admissionCycle, {
    label: 'Undergraduate Programme',
    value: 'Undergraduate Program',
  });
  const refreshedUndergraduateCycle = (
    await availableOptions(admissionCycle)
  ).find((option) => option.label === undergraduateCycle.label);
  if (!refreshedUndergraduateCycle) {
    throw new Error(
      `The ${undergraduateCycle.label} admission cycle is not available after refreshing the programme group.`,
    );
  }
  await chooseAndVerify(admissionCycle, refreshedUndergraduateCycle);

  await expect(page.locator('[name="motherName"]')).toHaveValue('Test Mother');
  await expect(page.locator('[name="relationName"]')).toHaveValue('Test Father');
  await expect(page.locator('[name="country"]')).toHaveValue('India');
  await expect(page.locator('[name="state"]')).toHaveValue('Karnataka');
  await expect(page.locator('[name="district"]')).toHaveValue('Bangalore Urban');
  await expect(page.locator('[name="pCountry"]')).toHaveValue('India');
  await expect(page.locator('[name="pState"]')).toHaveValue('Karnataka');
  await expect(page.locator('[name="pDistrict"]')).toHaveValue(
    'Bangalore Urban',
  );
  await expect(page.getByRole('button', { name: 'Submit' })).toBeVisible();

  await page.getByRole('button', { name: 'Submit' }).click();

  await expect
    .poll(
      async () =>
        /\/registration-complete(?:[/?#]|$)/.test(page.url()) ||
        (await page.getByRole('alert').count()) > 0,
      { message: 'Registration submit completes or reports validation errors' },
    )
    .toBe(true);

  if (!/\/registration-complete(?:[/?#]|$)/.test(page.url())) {
    const visibleFieldErrors = await page.locator('.error_shown').evaluateAll(
      (errors) =>
        errors
          .filter((error) => error.getBoundingClientRect().height > 0)
          .map(
            (error) =>
              error.parentElement?.querySelector('label')?.textContent?.trim() ??
              error.textContent?.trim(),
          ),
    );
    const validationAlert = await page.getByRole('alert').allTextContents();
    if (
      validationAlert.some((message) =>
        message.includes('Registration for the signed in user is already completed'),
      )
    ) {
      throw new Error(
        'The configured test account has already completed registration. ' +
          'Use a fresh dedicated account to test a new registration submission.',
      );
    }

    throw new Error(
      `Registration rejected. Alert: ${validationAlert.join('; ')}. ` +
        `Invalid fields: ${visibleFieldErrors.join(', ') || 'none reported'}.`,
    );
  }

  await expect(page).toHaveURL(/\/registration-complete(?:[/?#]|$)/);
  await expect(
    page.getByRole('heading', { name: 'Registration Process Started' }),
  ).toBeVisible();
  await expect(
    page.getByText(
      /Thank you for starting your application for the Undergraduate Programme - 2027/,
    ),
  ).toBeVisible();
  await expect(page.getByText(/Application Number - \w+/)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Continue' })).toBeVisible();
});
