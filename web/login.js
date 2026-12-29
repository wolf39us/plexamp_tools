(async function () {
  const form = document.getElementById('account');
  const fields = form.elements;
  const submit = form.querySelector('button');
  const message = document.getElementById('error');
  const {create, code, minimum} = await (await fetch('/api/auth')).json();
  if (create) {
    document.getElementById('heading').textContent = 'Create administrator';
    document.getElementById('intro').textContent = `Step 1 of 2 · Use at least ${minimum} characters. Numbers alone are allowed.`;
    fields.password.minLength = minimum;
    fields.password.autocomplete = 'new-password';
    fields.repeat.parentElement.hidden = false;
    fields.repeat.required = true;
    if (code) {
      fields.code.parentElement.hidden = false;
      fields.code.required = true;
    }
    submit.textContent = 'Continue to setup';
  }
  submit.disabled = false;
  form.onsubmit = async event => {
    event.preventDefault();
    if (create && fields.repeat.value !== fields.password.value) {
      message.textContent = 'Passwords do not match.';
      return;
    }
    submit.disabled = true;
    try {
      const response = await fetch('/api/auth/' + (create ? 'create' : 'login'), {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({name:fields.namedItem('name').value, password:fields.password.value, code:fields.code.value})
      });
      const data = await response.json();
      if (!data.ok) throw Error(data.error);
      location.reload();
    } catch (error) {
      message.textContent = error.message;
      submit.disabled = false;
    }
  };
})();
