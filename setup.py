"""Build hook: ship only the parts of apps/api that the MCP server imports.

pyproject.toml lists the packages. The rest of apps/api is the FastAPI demo
app, which needs fastapi, requests and other packages the wheel does not
depend on, so those modules would fail to import from an installed wheel.
tests/test_wheel_contents.py checks this list against the server's imports.
"""
from setuptools import setup
from setuptools.command.build_py import build_py

SHIPPED_APPS_MODULES = {
    "apps.__init__",
    "apps.api.__init__",
    "apps.api.catalog_extended",
    "apps.api.products",
    "apps.api.gateway.__init__",
    "apps.api.gateway.currency",
    "apps.api.gateway.engine",
    "apps.api.gateway.rules",
    "apps.api.gateway.rules_r11",
    "apps.api.gateway.rules_r12",
    "apps.api.gateway.types",
    "apps.api.negotiation.__init__",
    "apps.api.negotiation.catalog_pricing",
}


class BuildPy(build_py):
    def find_package_modules(self, package, package_dir):
        modules = super().find_package_modules(package, package_dir)
        if package != "apps" and not package.startswith("apps."):
            return modules
        return [m for m in modules if f"{m[0]}.{m[1]}" in SHIPPED_APPS_MODULES]


if __name__ == "__main__":
    setup(cmdclass={"build_py": BuildPy})
