"""Regresiones de LCOM4: accesos a propiedades, pares únicos y un recorrido por método."""

import textwrap

import astroid

from pypex.metrics.cohesion import lcom4 as lcom4_module
from pypex.metrics.cohesion.lcom4 import LCOM4
from pypex.parser.astroid_visitor import AstroidNodeVisitor
from pypex.parser.code_entities import Class, Function


def _class(source: str, name: str) -> Class:
    tree = astroid.parse(textwrap.dedent(source), module_name="sample")
    module = AstroidNodeVisitor(tree, "").analyze()
    return next(c for c in module.classes if c.name == name)


class TestPropertyConnections:
    def setup_method(self):
        self.metric = LCOM4()

    def test_property_read_connects_to_property_method(self):
        cls = _class(
            """
            class Temperature:
                def __init__(self, celsius):
                    self._celsius = celsius

                @property
                def fahrenheit(self):
                    return self._celsius * 9 / 5 + 32

                def describe(self):
                    return f"{self.fahrenheit} F"
            """,
            "Temperature",
        )
        result = self.metric.calculate_class(cls)
        # describe solo accede a la propiedad: sin la arista quedaba aislado (LCOM4 = 2)
        assert result["lcom4"] == 1.0
        assert result["method_connections"] == 1.0
        assert result["attribute_connections"] == 1.0  # __init__ y fahrenheit por _celsius

    def test_property_setter_assignment_connects(self):
        cls = _class(
            """
            class Box:
                @property
                def size(self):
                    return self._size

                @size.setter
                def size(self, value):
                    self._size = value

                def reset(self):
                    self.size = 0
            """,
            "Box",
        )
        assert self.metric.calculate_class(cls)["lcom4"] == 1.0

    def test_bound_method_reference_connects(self):
        cls = _class(
            """
            class Button:
                def handle(self):
                    return 1

                def register(self, bus):
                    bus.subscribe(self.handle)
            """,
            "Button",
        )
        assert self.metric.calculate_class(cls)["lcom4"] == 1.0

    def test_property_name_is_not_a_shared_attribute(self):
        cls = _class(
            """
            class Reader:
                @property
                def value(self):
                    return 1

                def a(self):
                    return self.value

                def b(self):
                    return self.value
            """,
            "Reader",
        )
        result = self.metric.calculate_class(cls)
        assert result["lcom4"] == 1.0
        # a-value y b-value por uso directo; no se cuenta a-b como atributo compartido
        assert result["method_connections"] == 2.0
        assert result["attribute_connections"] == 0.0


class TestUniquePairs:
    def setup_method(self):
        self.metric = LCOM4()

    def test_pair_sharing_several_attributes_counts_once(self):
        cls = _class(
            """
            class Rect:
                def __init__(self, w, h):
                    self.w = w
                    self.h = h

                def area(self):
                    return self.w * self.h

                def perimeter(self):
                    return 2 * (self.w + self.h)
            """,
            "Rect",
        )
        result = self.metric.calculate_class(cls)
        # 3 pares distintos aunque compartan 2 atributos (antes 6)
        assert result["attribute_connections"] == 3.0
        assert self.metric._count_attribute_connections(cls) == 3.0

    def test_duplicate_definitions_do_not_create_self_pairs(self):
        method_a = Function(name="a", parent_class="C")
        method_a.accessed_instance_attributes = {"x"}
        method_a_alt = Function(name="a", parent_class="C")
        method_a_alt.accessed_instance_attributes = {"x"}
        method_b = Function(name="b", parent_class="C")
        method_b.accessed_instance_attributes = {"x"}
        cls = Class(name="C", methods=[method_a, method_a_alt, method_b])
        result = self.metric.calculate_class(cls)
        assert result["attribute_connections"] == 1.0
        assert result["lcom4"] == 1.0


class TestSingleWalkPerMethod:
    def test_each_method_body_is_walked_once(self, monkeypatch):
        cls = _class(
            """
            class C:
                def __init__(self):
                    self.x = 1

                def a(self):
                    return self.x

                def b(self):
                    return self.a()
            """,
            "C",
        )
        walked: list[str] = []
        original = lcom4_module._receiver_attributes

        def counting(node, receiver):
            walked.append(node.name)
            return original(node, receiver)

        monkeypatch.setattr(lcom4_module, "_receiver_attributes", counting)
        result = LCOM4().calculate_class(cls)
        assert result["lcom4"] == 1.0
        assert sorted(walked) == ["__init__", "a", "b"]


class TestProtocolIsInterface:
    def test_protocol_with_generic_parameters(self):
        cls = Class(name="P", base_classes=["typing.Protocol[T]"])
        assert LCOM4._is_interface(cls) is True
