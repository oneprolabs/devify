---
layout: page
---

<script setup>
import Hero from '../.vitepress/theme/components/Hero.vue'
import Features from '../.vitepress/theme/components/Features.vue'
import HowItWorks from '../.vitepress/theme/components/HowItWorks.vue'
import UseCases from '../.vitepress/theme/components/UseCases.vue'
import OpenSourceBanner from '../.vitepress/theme/components/OpenSourceBanner.vue'
import Pricing from '../.vitepress/theme/components/Pricing.vue'
import ContactSection from '../.vitepress/theme/components/ContactSection.vue'
import Footer from '../.vitepress/theme/components/Footer.vue'
import { getHomeEnContent } from '../.vitepress/theme/data/home-en.js'

const { heroData, featuresData, howItWorksData, useCasesData, pricingData, contactData, footerData } = getHomeEnContent()
</script>

<Hero v-bind="heroData" />
<Features v-bind="featuresData" />
<HowItWorks v-bind="howItWorksData" />
<UseCases v-bind="useCasesData" />
<Pricing v-bind="pricingData" />
<OpenSourceBanner id="about" github-url="https://github.com/cloud2ai/devify" />
<ContactSection v-bind="contactData" />
<Footer v-bind="footerData" />
