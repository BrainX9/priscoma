# Move from the legacy Contracts Manager image to PRISCOMA

The `brainx9/contracts-manager` image remains available during the transition and includes an in-app notice for administrators. For new updates, change both the `app` and `worker` image references in your Compose file to `brainx9/priscoma` (or the matching GHCR image).

Before changing images, stop the application and create a database backup using the documented backup procedure. Keep the existing database and media volume mounts, environment file, and secret key unchanged. Start the new image and let its normal Django migrations run. Do not remove or recreate your volumes. No Docker socket access is required.

The legacy and PRISCOMA images contain the same application version; the legacy variant only adds the administrator migration notice. The new image does not show that notice.
