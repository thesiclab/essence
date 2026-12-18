export default {
  fetch(request) {
    // Send requests for non-assets (including the same-origin analytics endpoints) to the existing origin.
    return fetch(request, { redirect: 'manual' });
  },
};
