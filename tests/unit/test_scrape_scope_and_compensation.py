"""Pinned live source defects: rotating recommendations and pay as qualifications."""
import shutil
import pytest
from playwright.sync_api import sync_playwright
from jobagent.state import JobDescription
from jobagent.tools import scrape,jdtext

PAY_NOTICE=('The base salary range for this position is listed below. Final compensation will be determined based on '
            'factors including experience, qualifications, and location. Amazon also offers comprehensive benefits '
            'including health insurance, 401(k) matching, paid time off, and parental leave.')
PAY_LINE='USA, WA, SEATTLE - 143,700.00 - 194,400.00 USD annually'
REAL_QUAL='3+ years of full software development life cycle experience'


def test_compensation_notices_do_not_become_applicant_qualifications_or_missing_requirements():
    sections=[jdtext.Section('Preferred Qualifications',paragraphs=[REAL_QUAL,PAY_NOTICE,PAY_LINE])]
    labels={0:'preferred_qualifications'}
    jd=JobDescription(title='Software Development Engineer',company='Amazon',
        locations=['USA, WA, Seattle'],preferred_qualifications=[REAL_QUAL,PAY_NOTICE,PAY_LINE],
        pay_range={'min':143700,'max':194400,'currency':'USD','period':'year','raw':'143,700.00 - 194,400.00 USD annually'})
    original_pay=jd.pay_range.model_dump()
    raw='\n'.join([REAL_QUAL,PAY_NOTICE,PAY_LINE])
    scrape.apply_labeled(jd,sections,labels)
    scrape.ground_lists(jd,sections,labels,raw)
    assert jd.preferred_qualifications==[REAL_QUAL]
    assert PAY_NOTICE in jd.benefits and PAY_LINE in jd.benefits
    assert jd.pay_range.model_dump()==original_pay
    assert 'requirement items from the job description' not in scrape.completeness_problems(jd,sections,labels,raw,raw)


@pytest.mark.parametrize('notice',[PAY_NOTICE,PAY_LINE,'We offer comprehensive benefits including health insurance.'])
def test_model_misfiled_compensation_is_filtered_even_without_usable_section_labels(notice):
    jd=JobDescription(title='E',company='X',preferred_qualifications=[notice,REAL_QUAL])
    scrape.ground_lists(jd,[],{},notice+'\n'+REAL_QUAL)
    assert jd.preferred_qualifications==[REAL_QUAL]


@pytest.mark.parametrize('qualification',[
    'Experience administering health insurance and employee benefits.',
    'Experience with compensation and payroll systems.',
    'Knowledge of pay range transparency reporting.',
    'Build pay transparency reporting and compensation services.',
    '3+ years of experience with benefits systems supporting $100,000 - $200,000 USD annually.',
])
def test_compensation_domain_experience_and_actual_duties_are_preserved(qualification):
    assert jdtext.non_experience_category(qualification) is None
    jd=JobDescription(title='E',company='X',basic_qualifications=[qualification],responsibilities=[qualification])
    scrape.ground_lists(jd,[],{},qualification)
    assert jd.basic_qualifications==jd.responsibilities==[qualification]


@pytest.mark.parametrize('model_category',['technical_skills','responsibilities','other'])
@pytest.mark.parametrize('heading',[
    'Your experience described above must be in the following',
    'Experience must include',
    'Experience outlined above must involve',
])
def test_explicit_mandatory_experience_headings_keep_required_technology_bullets(heading,model_category):
    required=['Software development using C, C++, or Python.',
              'Experience with AI validation workloads such as LLM inference evaluation, and agentic framework integration.',
              'Hands-on experience with machine learning frameworks and runtimes such as PyTorch, OpenVINO, ONNX Runtime, or TensorFlow.',
              'Experience with industry-standard APIs and frameworks such as DirectX, OpenGL, OpenCL, or Vulkan.']
    jd=JobDescription(title='GPU Software Engineer',company='Intel',technical_skills=['C++','PyTorch','Vulkan'])
    sections=[jdtext.Section(heading,bullets=required)];labels={0:model_category}
    scrape.apply_labeled(jd,sections,labels)
    scrape.ground_lists(jd,sections,labels,'\n'.join([heading,*required]))
    assert all(item in jd.basic_qualifications for item in required)
    assert labels[0]=='basic_qualifications'
    assert jd.technical_skills==['C++','PyTorch','Vulkan']


def test_preferred_scope_and_negative_experience_wording_do_not_become_minimums():
    jd=JobDescription(title='E',company='X')
    labels={0:'technical_skills'}
    scrape.apply_labeled(jd,[jdtext.Section('Preferred experience must include',bullets=['Rust'])],labels)
    assert jd.preferred_qualifications==['Preferred experience must include','Rust']
    assert not jd.basic_qualifications and labels[0]=='preferred_qualifications'
    assert scrape.classify_heading('Your experience must not include unrelated records')!='basic_qualifications'


def test_benefits_resource_pointer_is_not_a_cultural_value_but_actual_traits_remain():
    pointer='See Intel Benefits for more details.'
    trait='Technical curiosity: Understand how software, GPU hardware and drivers interact.'
    jd=JobDescription(title='GPU Software Engineer',company='Intel',values=[trait,pointer])
    raw=trait+'\n'+pointer
    scrape.ground_lists(jd,[],{},raw)
    assert jd.values==[trait]
    assert jdtext.non_experience_category('See challenges as opportunities for learning.') is None


@pytest.fixture
def page():
    if not shutil.which('google-chrome'):pytest.skip('Chrome required')
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        yield browser.new_page()
        browser.close()


def posting(page,*,recommendation='Data Center Technician',hidden=False):
    material='Design and build distributed software services. '*35
    style=' style="display:none"' if hidden else ''
    page.set_content(f'''<h1>Software Development Engineer</h1><main id=job-detail-body>
      <div class=content{style}><section><h2>Description</h2><p>{material}</p></section>
      <section><h2>Basic Qualifications</h2><p>3+ years of software experience.</p></section>
      <section><h2>Preferred Qualifications</h2><p>Distributed systems experience.</p>
      <p>{PAY_NOTICE}</p><p>{PAY_LINE}</p></section></div>
      <aside class=sidebar><h2>Job details</h2><ul class=associations><li>USA, WA, Seattle</li></ul>
      <section class=related-jobs><h2>Recommended jobs</h2><p>{recommendation*100}</p></section></aside></main>''')


@pytest.mark.parametrize('remembered',[None,'#job-detail-body','main'])
def test_complete_posting_beats_cached_broad_root_and_rotating_recommendations(page,remembered):
    posting(page)
    selector,text=scrape._best_text(page,remembered)
    assert selector=='#job-detail-body .content'
    assert 'Description' in text and 'Basic Qualifications' in text and 'Preferred Qualifications' in text
    assert PAY_NOTICE in text and PAY_LINE in text
    assert 'Recommended jobs' not in text and 'Data Center Technician' not in text
    blocks=jdtext.render(jdtext.blocks(page,selector=selector))
    header=scrape._header_text(page)
    assert any('USA, WA, Seattle' in x for x in header)
    assert not any('Data Center Technician' in x or 'Recommended jobs' in x for x in header)
    posting(page,recommendation='Unrelated Intern - Updated yesterday')
    new_selector,new_text=scrape._best_text(page,selector)
    assert new_selector==selector and new_text==text
    assert jdtext.render(jdtext.blocks(page,selector=new_selector))==blocks


def test_hidden_or_partial_description_does_not_override_a_still_usable_selector(page):
    posting(page,hidden=True)
    assert scrape._best_text(page,'main')[0]=='main'
    posting(page)
    page.locator('.content h2').filter(has_text='Description').evaluate('e=>e.remove()')
    assert scrape._best_text(page,'main')[0]=='main'
