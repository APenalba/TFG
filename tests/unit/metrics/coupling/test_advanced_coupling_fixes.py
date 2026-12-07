"""Regresiones de acoplamiento avanzado: MPC, RFC, abstracción y Ca/Ce del proyecto."""

import builtins

import pytest

from pypex.metrics.coupling import advanced_coupling
from pypex.metrics.coupling.advanced_coupling import (
    AdvancedCouplingMetric,
    is_builtin_call,
    module_dependencies,
)
from pypex.parser.code_entities import Class, Function, Import, Module, Project


def _method(name: str, calls: set[str], local_variables: set[str] | None = None) -> Function:
    return Function(
        name=name,
        calls=calls,
        local_variables=local_variables if local_variables is not None else {"self"},
        parent_class="pkg.mod.Svc",
    )


def _import(module: str, *names: str, level: int = 0, **aliases: str) -> Import:
    return Import(
        module=module,
        line=1,
        names=list(names) or [module],
        is_from=bool(names),
        level=level,
        is_wildcard_import=names == ("*",),
        aliases=aliases,
    )


def _module(name: str, *imports: Import, classes=None, package_init: bool = False) -> Module:
    return Module(
        name=name,
        imports=list(imports),
        classes=classes or [],
        is_package_init=package_init,
    )


class TestBuiltinNames:
    def test_builtin_names_are_precomputed(self):
        assert advanced_coupling._BUILTIN_NAMES == frozenset(dir(builtins))

    @pytest.mark.parametrize(
        ("call", "expected"),
        [("len", True), ("builtins.dict.get", True), ("lenx", False), ("pkg.len", False)],
    )
    def test_is_builtin_call(self, call, expected):
        assert is_builtin_call(call) is expected


class TestMessagePassingAndResponse:
    def setup_method(self):
        self.metric = AdvancedCouplingMetric()

    def test_local_variable_and_stdlib_calls_are_not_mpc(self):
        cls = Class(
            name="Svc",
            methods=[
                _method(
                    "a",
                    {"items.append", "conn.execute", "os.path.join", "json.dumps"},
                    local_variables={"self", "items", "conn"},
                )
            ],
        )
        result = self.metric.calculate_class(cls)
        assert result["mpc"] == 0.0
        assert result["cbo"] == 0.0

    def test_project_and_third_party_calls_are_mpc(self):
        cls = Class(
            name="Svc",
            methods=[
                _method("a", {"pkg.repo.Repo.save", "requests.Session.get", "self.cache.get"})
            ],
        )
        result = self.metric.calculate_class(cls)
        assert result["mpc"] == 3.0
        assert result["external_classes_used"] == 3.0

    def test_builtins_are_not_part_of_rfc(self):
        cls = Class(
            name="Svc",
            methods=[
                _method("a", {"len", "print", "builtins.list.append", "builtins.super"}),
                _method("b", {"pkg.repo.Repo.save"}),
            ],
        )
        result = self.metric.calculate_class(cls)
        assert result["rfc"] == 3.0  # 2 métodos propios + Repo.save
        assert result["external_methods_called"] == 1.0
        assert result["mpc"] == 1.0

    def test_base_class_calls_are_mpc_but_not_extra_cbo(self):
        cls = Class(
            name="Svc",
            base_classes=["pkg.base.Base"],
            methods=[_method("a", {"pkg.base.Base.setup"})],
        )
        result = self.metric.calculate_class(cls)
        assert result["mpc"] == 1.0
        assert result["cbo"] == 1.0  # solo la herencia


class TestAbstractness:
    def setup_method(self):
        self.metric = AdvancedCouplingMetric()

    def test_protocol_subclasses_count_as_abstract(self):
        module = _module(
            "pkg.ports",
            classes=[
                Class(name="Port", base_classes=["typing.Protocol"]),
                Class(name="GenericPort", base_classes=["typing.Protocol[T]"]),
                Class(name="Base", is_abstract_class=True),
                Class(name="Impl", base_classes=["pkg.ports.Port"]),
            ],
        )
        result = self.metric.calculate_module(module)
        assert result["abstract_classes"] == 3.0
        assert result["abstractness"] == 0.75


class TestModuleDependencies:
    def test_isolated_module_uses_package_heuristic(self):
        module = _module(
            "pkg.service",
            _import("os"),
            _import("os.path"),
            _import("astroid", "nodes"),
            _import("__future__", "annotations"),
            _import("pkg.repo", "Repo"),
            _import("", "models", level=1),
        )
        deps = module_dependencies(module)
        assert deps.internal == {"pkg.repo", "pkg.models"}
        assert deps.external == {"os", "astroid"}
        result = AdvancedCouplingMetric().calculate_module(module)
        assert (result["ce"], result["ce_internal"], result["ce_external"]) == (4.0, 2.0, 2.0)
        assert result["ca"] == 0.0

    def test_submodule_imports_depend_on_the_submodule_not_the_package(self):
        names = {"pkg", "pkg.a", "pkg.b", "pkg.c"}
        module = _module("pkg.c", _import("pkg", "a", "b"))
        assert module_dependencies(module, names).internal == {"pkg.a", "pkg.b"}

    def test_symbol_import_from_package_depends_on_init(self):
        names = {"pkg", "pkg.a", "pkg.c"}
        module = _module("pkg.c", _import("pkg", "a", "helper"))
        assert module_dependencies(module, names).internal == {"pkg.a", "pkg"}

    def test_aliases_are_resolved_to_original_names(self):
        names = {"pkg", "pkg.a", "pkg.c"}
        module = _module("pkg.c", _import("pkg", "alias_a", a="alias_a"))
        assert module_dependencies(module, names).internal == {"pkg.a"}

    def test_dotted_import_uses_most_specific_project_module(self):
        names = {"pkg", "pkg.sub", "pkg.sub.mod", "pkg.c"}
        module = _module("pkg.c", _import("pkg.sub.mod"), _import("pkg.sub.missing"))
        assert module_dependencies(module, names).internal == {"pkg.sub.mod", "pkg.sub"}

    def test_relative_imports_in_package_init(self):
        names = {"pkg", "pkg.a"}
        module = _module("pkg", _import("", "a", level=1), package_init=True)
        assert module_dependencies(module, names).internal == {"pkg.a"}

    def test_relative_import_of_unanalysed_module_is_internal(self):
        module = _module("pkg.c", _import("missing", "x", level=1))
        deps = module_dependencies(module, {"pkg.c"})
        assert deps.internal == {"pkg.missing"}
        assert deps.external == frozenset()

    def test_self_import_is_ignored(self):
        module = _module("pkg.c", _import("pkg.c", "x"))
        assert module_dependencies(module, {"pkg.c"}).internal == frozenset()


class TestProjectCoupling:
    def test_afferent_and_efferent_coupling(self):
        provider = _module("pkg.provider", _import("os"))
        consumer = _module(
            "pkg.consumer",
            _import("pkg.provider", "Provider"),
            _import("pkg", "provider"),  # misma dependencia, solo cuenta una vez
            _import("requests"),
        )
        other = _module("pkg.other", _import("", "provider", level=1))
        init = _module("pkg", package_init=True)
        project = Project(name="p", modules=[provider, consumer, other, init])

        result = AdvancedCouplingMetric().calculate_project(project)

        # provider: Ca 2 (consumer y other); el resto, 0
        assert result["max_ca"] == 2.0
        assert result["avg_ca"] == 0.5
        # Ce: provider 1 (os), consumer 2 (provider, requests), other 1, init 0
        assert result["max_ce"] == 2.0
        assert result["total_dependencies"] == 4.0
        assert result["internal_dependencies"] == 2.0
        assert result["external_dependencies"] == 2.0

    def test_package_init_not_counted_for_submodule_imports(self):
        init = _module("pkg", package_init=True)
        a = _module("pkg.a")
        b = _module("pkg.b", _import("pkg", "a"))
        project = Project(name="p", modules=[init, a, b])

        stats = AdvancedCouplingMetric()._collect_module_stats(
            project.modules,
            advanced_coupling._project_dependencies(project.modules),
            advanced_coupling._count_afferent_coupling(
                advanced_coupling._project_dependencies(project.modules)
            ),
        )
        assert stats["ca"] == [0, 1, 0]
        assert stats["ce_internal"] == [0.0, 0.0, 1.0]
        # pkg.b: I = 1/(0+1) = 1; pkg.a: I = 0/(1+0) = 0
        assert stats["instability"] == [0.0, 0.0, 1.0]
