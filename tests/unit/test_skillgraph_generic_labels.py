"""Filter generic graph labels without changing owner-approved prose ownership."""
from jobagent.tools import skillgraph as SG


def test_generic_singletons_are_filtered_and_named_technology_punctuation_is_kept():
    named = ["Python", "C", "C++", "C#", "R", "Go", ".NET", "Git", "SQL", "Node.js", "CI/CD"]
    assert SG.clean_skills(["Algorithms", "Frameworks, Tools", "Databases", "Engineering", "Systems", *named]) == named
    assert SG.clean_skills(["Kubernetes.", "- Docker", "• Terraform"]) == ["Kubernetes", "Docker", "Terraform"]


def test_legacy_generic_neighbor_is_not_suggested_even_when_owned():
    g = SG.Graph()
    role = g.add("role", "ml")
    duty = g.add("duty", "model training")
    torch = g.add("skill", "PyTorch")
    generic = g.add("skill", "Algorithms")
    real = g.add("skill", "TensorFlow")
    for posting in ("a", "b"):
        g.link(role, duty, posting)
        for skill in (torch, generic, real):
            g.link(duty, skill, posting)
    result = SG.suggest(g, ["PyTorch"], "ml", {"algorithms", "tensorflow"}, set(), 10)
    assert [item["skill"] for item in result["owned"]] == ["TensorFlow"]
    assert not result["review"]
