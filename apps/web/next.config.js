/** @type {import('next').NextConfig} */
// Do not list API_URL under "env" here: that writes the build machine's value
// into the bundle, and the one set in Docker Compose or Helm is ignored.
const nextConfig = {
  output: "standalone",
};

module.exports = nextConfig;
